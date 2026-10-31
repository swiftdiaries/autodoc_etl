import type { Context } from "@earendil-works/chord/context";
import type { Models } from "@earendil-works/pi-ai/models";
import { CodemodeSandbox } from "@earendil-works/pi-codemode";
import { createRegistry, defineExtension, GenerationTask, Harness, hook, type Storage } from "@earendil-works/pi-durable";
import { createCodemodeExtension } from "@earendil-works/pi-durable/codemode";
import { Job, type Target } from "./domain.ts";
import { createDocOps } from "./ops/doc-ops.ts";
import { llmOps } from "./ops/llm-ops.ts";
import { parseMoney } from "./ops/money.ts";
import { checkOps } from "./ops/validate.ts";
import { SandboxRegistry, type SandboxProvider } from "./sandbox/provider.ts";

export interface AutodocOptions {
	storage: Storage;
	models: Models;
	sandboxes: readonly SandboxProvider[];
	defaultSandbox: string;
	agentModel: { provider: string; modelId: string };
	/** Where per-job workspaces are created. */
	workRoot: string;
	/** Answers the agent may give without a committed result before the job fails. */
	maxRevisions?: number;
}

export interface JobRequest {
	pdfPath: string;
	target: Target;
	/** Resubmitting the same id returns the same job. */
	requestId: string;
}

export interface Autodoc {
	submit(request: JobRequest, context: Context): Promise<{ conversationId: string; wait(context: Context): Promise<unknown> }>;
	close(context: Context): Promise<void>;
}

export async function openAutodoc(options: AutodocOptions, context: Context): Promise<Autodoc> {
	const sandboxes = new SandboxRegistry();
	for (const provider of options.sandboxes) sandboxes.register(provider);

	const registry = createRegistry();
	registry.install(
		createCodemodeExtension({
			sandbox: new CodemodeSandbox({
				memoryLimitBytes: 256 * 1024 * 1024,
				globals: [{ name: "parseMoney", execute: (raw) => parseMoney(...(raw as [string, number?])) ?? null, spread: true }],
			}),
		}),
	);
	registry.install(
		defineExtension({
			name: "autodoc",
			// Ops reach their sandbox through `sandboxes` and the Job doc, not the Harness `env`; there is no shell tool.
			tools: [...createDocOps({ sandboxes }), ...llmOps, ...checkOps],
			hooks: [
				hook(GenerationTask, {
					// The only stop rule: a run that answers without a committed result is sent back, up to maxRevisions.
					onYield: async (_answer, api, hookContext) => {
						const job = await api.snapshot(Job, api.conversationId, hookContext);
						if (job?.result !== undefined) return undefined;
						// pseudocode: n = memo("revisions") + 1; if n > maxRevisions -> undefined (submission ends unanswered)
						return { continue: "No result was accepted. Fix the issues and call emit_result." };
					},
				}),
			],
			// sections: [section("autodoc", () => OP_ALGEBRA_PROMPT + target schemas + top-k stored pipelines by layoutSimilarity)],
		}),
	);

	const harness = await Harness.open(options.storage, { models: options.models, registry }, context);
	harness.resume();

	return {
		async submit(_request, _context) {
			// pseudocode:
			//   hostDir = join(workRoot, requestId); copy pdfPath -> hostDir/input.pdf (idempotent)
			//   conversation = find by requestId, else harness.createConversation({ agent: { model, modelTools: ["codemode"] },
			//     init: tx => Object.assign(tx.doc(Job, id), { pdfPath, target, sandbox: { provider, hostDir, allowedHosts: [] } }) })
			//   submission = conversation.submit({ type: "input", content: kickoff(target), requestId })
			//   wait = submission.wait() then snapshot(Job).result; release the sandbox
			throw new Error("not implemented");
		},
		async close(closeContext) {
			await harness.close(closeContext);
			await sandboxes.closeAll(closeContext);
		},
	};
}
