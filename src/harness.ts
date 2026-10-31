import { createHash } from "node:crypto";
import { copyFile, mkdir } from "node:fs/promises";
import { constants } from "node:fs";
import { basename, join, resolve, sep } from "node:path";
import type { JsonValue } from "@earendil-works/chord";
import type { Context } from "@earendil-works/chord/context";
import type { Models } from "@earendil-works/pi-ai/models";
import { CodemodeSandbox } from "@earendil-works/pi-codemode";
import { AssistantEntry, type Conversation, type ConversationId, createRegistry, defineExtension, Harness, hook, type ModelRef, type Storage, ToolTask, UsageDoc } from "@earendil-works/pi-durable";
import { createCodemodeExtension } from "@earendil-works/pi-durable/codemode";
import { DEFAULT_SCOPE, Job, makeTask, Requests, type Target, type Task } from "./domain.ts";
import type { Similarity } from "./library.ts";
import { createDocOps } from "./ops/doc-ops.ts";
import { createLlmOps } from "./ops/llm-ops.ts";
import { parseMoney } from "./ops/money.ts";
import { checkOps } from "./ops/validate.ts";
import { autodocSection, describeTask } from "./prompt.ts";
import { SandboxRegistry, type SandboxProvider } from "./sandbox/provider.ts";
import { closeJobTrace, failSpan, openJobTrace, sha, startSpan, traceIdOf } from "./telemetry.ts";
import { traceHooks, traceTools } from "./trace-hooks.ts";

export interface AutodocOptions {
	storage: Storage;
	models: Models;
	sandboxes: readonly SandboxProvider[];
	defaultSandbox: string;
	agentModel: ModelRef;
	/** Model the LLM ops use unless a call names one. Default: the agent model. */
	extractModel?: ModelRef;
	/** Where per-job workspaces are created. */
	workRoot: string;
	/** Answers the agent may give without a committed result before the job fails. Default 3. */
	maxRevisions?: number;
	/** Model requests in flight per LLM op. Default 4. */
	concurrency?: number;
	/** Ranks stored pipelines for few-shot reuse. Default `layoutSimilarity` in domain.ts. */
	similarity?: Similarity;
}

export interface JobRequest {
	pdfPath: string;
	target: Target;
	/** Extract only this fund from a document that holds several. Part of the job's identity. */
	fund?: string;
	/** With `fund`: report the master fund's holdings behind a feeder instead of the feeder's own schedule. */
	lookThrough?: boolean;
	/** Resubmitting the same id returns the same job. */
	requestId: string;
	/** Pipeline library partition this job reads from and writes to. Default "default". */
	scope?: string;
	/** Trace metadata and tags (e.g. an eval experiment id). Not part of job identity. */
	labels?: Readonly<Record<string, string>>;
}

export interface JobStats {
	usdCost: number;
	/** Model answers in the job's conversation. */
	turns: number;
	/** Codemode scripts the agent ran. */
	scripts: number;
}

export interface JobHandle {
	readonly conversationId: ConversationId;
	/** LangSmith trace id (a UUID) of this submission's job run; undefined when tracing is off. */
	readonly traceId: string | undefined;
	/** The result `emit_result` accepted. Rejects when the agent gives up before one is committed. */
	wait(context: Context): Promise<JsonValue>;
	stats(context: Context): Promise<JobStats>;
}

export interface Autodoc {
	submit(request: JobRequest, context: Context): Promise<JobHandle>;
	close(context: Context): Promise<void>;
}

const REVISION_PROMPT = "No result was accepted yet. Read the issues emit_result returned, fix the script, and call emit_result again.";

/**
 * A job's key in the Requests index and, hashed, its workspace directory: the id is caller input, never a path. The
 * fund parts are appended only when set, so a job without them keeps the key it always had.
 */
const requestKey = (scope: string, requestId: string, task: Pick<Task, "fund" | "lookThrough">) =>
	`${scope}\0${requestId}${task.fund === undefined ? "" : `\0fund\0${task.fund}`}${task.lookThrough ? "\0lookThrough" : ""}`;
export const jobDirName = (scope: string, requestId: string, task: Pick<Task, "fund" | "lookThrough"> = {}) => createHash("sha256").update(requestKey(scope, requestId, task)).digest("hex").slice(0, 32);

function kickoff(task: Task): string {
	return [
		describeTask(task),
		"Work only through the codemode tool: inspect the document, look at what you need with peek, write the extraction as one script, and finish with tools.emit_result.",
		"When emit_result reports accepted, answer with one line. If it reports issues, revise the script and call it again.",
	].join(" ");
}

/**
 * Ends the run after a script whose emit_result committed a result without issues, so the model is not asked again just
 * to say so. A result with medium issues leaves the turn to the model, which often fixes them. emit_result cannot end the
 * run itself: codemode drops a nested call's `control`, so the model-issued codemode call carries it.
 */
const endOnCommittedResult = hook(ToolTask, {
	async afterTool(call, result, api, context) {
		if (call.name !== "codemode" || call.parent !== undefined || result.isError === true) return undefined;
		const job = await api.snapshot(Job, api.conversationId, context);
		return job?.result === undefined || job.resultIssues !== 0 ? undefined : { ...result, control: { ...result.control, terminate: true } };
	},
});

export async function openAutodoc(options: AutodocOptions, context: Context): Promise<Autodoc> {
	const sandboxes = new SandboxRegistry();
	for (const provider of options.sandboxes) sandboxes.register(provider);
	const maxRevisions = options.maxRevisions ?? 3;
	const extractModel = options.extractModel ?? options.agentModel;

	const registry = createRegistry();
	registry.install(
		createCodemodeExtension({
			sandbox: new CodemodeSandbox({ memoryLimitBytes: 256 * 1024 * 1024 }),
			models: false,
			globals: [{ name: "parseMoney", spread: true, execute: async (args) => parseMoney(...(args as [string, number?])) ?? null }],
		}),
	);
	registry.install(
		defineExtension({
			name: "autodoc",
			// Ops reach their sandbox through `sandboxes` and the Job doc, not the Harness `env`; there is no shell tool.
			tools: traceTools([...createDocOps({ sandboxes }), ...createLlmOps({ sandboxes, extractModel, concurrency: options.concurrency }), ...checkOps]),
			hooks: [...traceHooks(), endOnCommittedResult],
			sections: [autodocSection(options.similarity === undefined ? {} : { similarity: options.similarity })],
		}),
	);

	const harness = await Harness.open(options.storage, { models: options.models, registry }, context);

	async function conversationFor(request: JobRequest, task: Task, scope: string, hostDir: string, openContext: Context) {
		const key = requestKey(scope, request.requestId, task);
		const known = (await harness.snapshot(Requests, openContext))?.byRequestId[key];
		const existing = known === undefined ? undefined : await harness.conversation(known as ConversationId, openContext);
		if (existing !== undefined) {
			const job = await harness.snapshot(Job, existing.id, openContext);
			if (job?.scope !== scope || job.pdfPath !== request.pdfPath || job.target !== request.target) {
				throw new Error(`request ${request.requestId} in scope ${scope} already names ${job?.pdfPath} for ${job?.target}`);
			}
			return { conversation: existing, resumed: true };
		}
		const conversation = await harness.createConversation(
			{
				ownership: { kind: "ownerless" },
				agent: { model: options.agentModel },
				init: async (tx, conversationId) => {
					Object.assign(await tx.doc(Job, conversationId), {
						pdfPath: request.pdfPath,
						target: task.target,
						...(task.fund === undefined ? {} : { fund: task.fund }),
						...(task.lookThrough ? { lookThrough: true } : {}),
						scope,
						sandbox: { provider: options.defaultSandbox, hostDir, allowedHosts: [] },
					});
					(await tx.doc(Requests)).byRequestId[key] = conversationId;
				},
			},
			openContext,
		);
		return { conversation, resumed: false };
	}

	/** Model answers a conversation already holds. */
	async function answersIn(conversation: Conversation, readContext: Context): Promise<number> {
		const page = await conversation.entries({ order: "ascending" }, 10_000, undefined, readContext);
		return page.items.filter((entry) => AssistantEntry.is(entry)).length;
	}

	return {
		async submit(request, submitContext) {
			const scope = request.scope ?? DEFAULT_SCOPE;
			const task = makeTask(request);
			const workRoot = resolve(options.workRoot);
			const hostDir = resolve(workRoot, jobDirName(scope, request.requestId, task));
			if (!hostDir.startsWith(workRoot + sep)) throw new Error(`workspace ${hostDir} escapes ${workRoot}`);
			await mkdir(join(hostDir, "artifacts"), { recursive: true });
			await copyFile(request.pdfPath, join(hostDir, "input.pdf"), constants.COPYFILE_EXCL).catch((error: NodeJS.ErrnoException) => {
				if (error.code !== "EEXIST") throw error;
			});
			const { conversation, resumed } = await conversationFor(request, task, scope, hostDir, submitContext);
			const answered = resumed ? await answersIn(conversation, submitContext) : 0;
			const priorTraceIds = resumed ? ((await harness.snapshot(Job, conversation.id, submitContext))?.traceIds ?? []) : [];
			const jobSpan = startSpan(`job ${request.requestId}`, "chain", {
				"autodoc.doc_id": basename(request.pdfPath, ".pdf"),
				"autodoc.request_id": request.requestId,
				"autodoc.scope_hash": sha(scope),
				"autodoc.target": task.target,
				...(task.fund === undefined ? {} : { "autodoc.fund": task.fund }),
				...(task.lookThrough ? { "autodoc.look_through": true } : {}),
				"autodoc.sandbox.provider": options.defaultSandbox,
				ls_provider: options.agentModel.provider,
				ls_model_name: options.agentModel.modelId,
				"autodoc.extract_model": `${extractModel.provider}/${extractModel.modelId}`,
			});
			if (resumed) jobSpan.setAttributes({ "autodoc.resumed": true, "autodoc.resumed_turns": answered, "autodoc.prior_trace_ids": priorTraceIds });
			const traceId = traceIdOf(jobSpan);
			if (traceId !== undefined) {
				await conversation.commit(async (tx) => {
					const doc = await tx.doc(Job, conversation.id);
					doc.traceIds = [...(doc.traceIds ?? []), traceId];
				}, submitContext);
			}
			jobSpan.label(request.labels);
			jobSpan.content({ input: kickoff(task) });
			const jobTrace = openJobTrace(conversation.id, jobSpan, answered);
			// Not at open: a pending generation resumed there would run before this job trace exists, and its model call and spend would go untraced.
			harness.resume();
			// Not at open: a pending generation resumed there would run before this job trace exists, and its model call and spend would go untraced.
			let submission = await conversation.submit({ type: "input", content: kickoff(task), requestId: request.requestId }, submitContext);

			const settle = async (waitContext: Context): Promise<JsonValue> => {
				for (;;) {
					await submission.wait(waitContext);
					const job = await harness.snapshot(Job, conversation.id, waitContext);
					const revisions = job?.revisions ?? 0;
					if (job?.result !== undefined || revisions >= maxRevisions) {
						await sandboxes.release(hostDir, waitContext);
						if (job?.result === undefined) throw new Error(`job ${request.requestId}: no accepted result after ${revisions} revisions`);
						return job.result;
					}
					jobTrace.revision = revisions + 1;
					submission = await conversation.submit({ type: "input", content: REVISION_PROMPT, requestId: `${request.requestId}/rev${revisions + 1}` }, waitContext);
					await conversation.commit(async (tx) => {
						(await tx.doc(Job, conversation.id)).revisions = revisions + 1;
					}, waitContext);
				}
			};

			return {
				conversationId: conversation.id,
				traceId: traceIdOf(jobSpan),
				// The revision loop lives here, not in an onYield hook: a continuation runs in a successor generation task,
				// so a hook memo cannot count answers, and hooks cannot write the Job doc. Each revision is its own
				// idempotent submission, so a reopened Harness resumes the count from the doc.
				async wait(waitContext) {
					try {
						const result = await settle(waitContext);
						jobSpan.setAttribute("autodoc.accepted", true);
						jobSpan.content({ output: result });
						return result;
					} catch (error) {
						jobSpan.setAttribute("autodoc.accepted", false);
						failSpan(jobSpan, error);
						throw error;
					} finally {
						const usage = await harness.snapshot(UsageDoc, conversation.id, waitContext).catch(() => undefined);
						const usdCost = [...Object.values(usage?.models ?? {}), ...Object.values(usage?.tools ?? {})].reduce((total, entry) => total + entry.cost.total, 0);
						jobSpan.setAttributes({ "autodoc.revisions": jobTrace.revision, "autodoc.usd_cost": usdCost });
						closeJobTrace(conversation.id);
						jobSpan.end();
					}
				},
				async stats(statsContext) {
					const usage = await harness.snapshot(UsageDoc, conversation.id, statsContext);
					const usdCost = [...Object.values(usage?.models ?? {}), ...Object.values(usage?.tools ?? {})].reduce((total, entry) => total + entry.cost.total, 0);
					const page = await conversation.entries({ order: "ascending" }, 10_000, undefined, statsContext);
					const answers = page.items.filter((entry) => AssistantEntry.is(entry));
					const scripts = answers.flatMap((entry) => entry.model ?? []).reduce((count, message) => {
						if (message.role !== "assistant") return count;
						return count + message.content.filter((block) => block.type === "toolCall" && block.name === "codemode").length;
					}, 0);
					return { usdCost, turns: answers.length, scripts };
				},
			};
		},
		async close(closeContext) {
			await harness.close(closeContext);
			await sandboxes.closeAll(closeContext);
		},
	};
}
