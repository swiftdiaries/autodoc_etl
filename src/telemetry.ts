import { AsyncLocalStorage } from "node:async_hooks";
import { createHash } from "node:crypto";
import { type Client, RunTree } from "langsmith";
import type { Usage } from "@earendil-works/pi-ai";

type Id = { toString(): string };
type Fields = Record<string, unknown>;

/**
 * Library-side tracing through the langsmith SDK. Every call is a no-op until `enableTracing` installs a client
 * (see telemetry-setup.ts), so untraced runs pay nothing and expose no trace id.
 */
interface Sink {
	client: Client;
	project: string;
}

let sink: Sink | undefined;
const inflight = new Set<Promise<unknown>>();
const current = new AsyncLocalStorage<Span>();

export function enableTracing(next: Sink | undefined): void {
	sink = next;
}

/** Resolves once every run started so far has been created and patched; export failures are logged, never thrown into the job. */
export async function settleTraces(): Promise<void> {
	while (inflight.size > 0) await Promise.allSettled([...inflight]);
	await sink?.client.awaitPendingTraceBatches?.();
}

function track(work: Promise<unknown>): Promise<unknown> {
	const guarded = work.catch((error: unknown) => console.error(`trace export failed: ${error instanceof Error ? error.name : "error"}`));
	inflight.add(guarded);
	void guarded.finally(() => inflight.delete(guarded));
	return guarded;
}

/** Prompts, model output and document text may be real PDF content; they leave the process only on request. */
export const captureContent = (): boolean => process.env.AUTODOC_TRACE_CONTENT === "1";

export const sha = (value: unknown): string =>
	createHash("sha256")
		.update(typeof value === "string" ? value : (JSON.stringify(value) ?? "undefined"))
		.digest("hex")
		.slice(0, 16);

/** Size and hash of a value that `Span.content` may withhold, so a trace still shows that it was there. */
export function sizeFields(key: string, value: unknown): Fields {
	const text = typeof value === "string" ? value : (JSON.stringify(value) ?? "");
	return { [`${key}.size`]: text.length, [`${key}.sha`]: sha(text) };
}

export type SpanKind = "chain" | "tool" | "llm";

/** One LangSmith run. Metadata accumulates as the work goes; inputs, outputs and the error land when it ends. */
export class Span {
	private readonly metadata: Fields = {};
	private readonly inputs: Fields = {};
	private readonly outputs: Fields = {};
	private readonly tags: string[] = [];
	private error: string | undefined;
	private ended = false;
	private posted: Promise<unknown> = Promise.resolve();

	constructor(private readonly run: RunTree | undefined) {
		if (run !== undefined) this.posted = track(run.postRun());
	}

	get traceId(): string | undefined {
		return this.run?.trace_id;
	}

	get runId(): string | undefined {
		return this.run?.id;
	}

	/** Child runs hang off this one in the same trace. */
	child(name: string, kind: SpanKind): Span {
		return new Span(this.run?.createChild({ name, run_type: kind, inputs: {} }));
	}

	setAttribute(key: string, value: unknown): void {
		this.metadata[key] = value;
	}

	setAttributes(fields: Fields): void {
		Object.assign(this.metadata, fields);
	}

	/** Caller labels become run metadata and `key:value` tags, so LangSmith filters traces by them. */
	label(labels: Readonly<Record<string, string>> | undefined): void {
		for (const [key, value] of Object.entries(labels ?? {})) {
			this.metadata[key] = value;
			this.tags.push(`${key}:${value}`);
		}
	}

	/** What went in and came out, recorded only under AUTODOC_TRACE_CONTENT=1. */
	content(io: { input?: unknown; output?: unknown }): void {
		if (!captureContent()) return;
		if (io.input !== undefined) this.inputs.input = io.input;
		if (io.output !== undefined) this.outputs.output = io.output;
	}

	/** Token counts, which LangSmith prices from the model name in the metadata. Always recorded: they carry no content. */
	usage(usage: Usage | undefined): void {
		if (usage === undefined) return;
		this.outputs.usage_metadata = {
			input_tokens: usage.input,
			output_tokens: usage.output,
			total_tokens: usage.totalTokens,
			input_token_details: { cache_read: usage.cacheRead, cache_creation: usage.cacheWrite },
		};
		this.metadata["autodoc.usd_cost"] = usage.cost.total;
	}

	fail(error: unknown): void {
		const name = error instanceof Error ? error.name : "Error";
		const message = error instanceof Error ? error.message : String(error);
		this.metadata["error.type"] = name;
		Object.assign(this.metadata, sizeFields("autodoc.error", message));
		this.error = captureContent() ? message : name;
	}

	end(): void {
		if (this.ended || this.run === undefined) return;
		this.ended = true;
		const run = this.run;
		Object.assign(run.inputs, this.inputs);
		run.tags = [...(run.tags ?? []), ...this.tags];
		void track(this.posted.then(async () => {
			await run.end(this.outputs, this.error, undefined, this.metadata);
			// Inputs are gated content filled in after postRun; the SDK drops patched inputs unless told otherwise.
			await run.patchRun({ excludeInputs: false });
		}));
	}
}

export function startSpan(name: string, kind: SpanKind, attributes: Fields, parent?: Span): Span {
	const owner = parent ?? current.getStore();
	const span =
		owner !== undefined
			? owner.child(name, kind)
			: sink === undefined
				? new Span(undefined)
				: new Span(new RunTree({ name, run_type: kind, inputs: {}, project_name: sink.project, client: sink.client, tracingEnabled: true }));
	span.setAttributes(attributes);
	return span;
}

/** The span's trace id, or undefined when tracing is off. */
export const traceIdOf = (span: Span): string | undefined => span.traceId;

/** Error messages can quote document cells or model output, so they follow the same content gate as prompts. */
export const failSpan = (span: Span, error: unknown): void => span.fail(error);

/** Run `fn` with `span` active (so nested `withSpan` calls parent to it), end it, and mark failures. */
export async function inSpan<T>(span: Span, fn: (span: Span) => Promise<T>): Promise<T> {
	try {
		return await current.run(span, () => fn(span));
	} catch (error) {
		span.fail(error);
		throw error;
	} finally {
		span.end();
	}
}

export const withSpan = <T>(name: string, kind: SpanKind, attributes: Fields, fn: (span: Span) => Promise<T>, parent?: Span): Promise<T> =>
	inSpan(startSpan(name, kind, attributes, parent), fn);

/** Live spans of one conversation: the job, the agent turn in progress, and tool tasks by id for nested parenting. */
export interface JobTrace {
	job: Span;
	turn?: Span;
	chat?: Span;
	turns: number;
	revision: number;
}

const jobs = new Map<string, JobTrace>();
const taskSpans = new Map<string, Span>();

export const jobTrace = (conversationId: Id): JobTrace | undefined => jobs.get(String(conversationId));
export const openJobTrace = (conversationId: Id, job: Span): JobTrace => {
	const entry: JobTrace = { job, turns: 0, revision: 0 };
	jobs.set(String(conversationId), entry);
	return entry;
};
export const closeJobTrace = (conversationId: Id): void => {
	const entry = jobs.get(String(conversationId));
	jobs.delete(String(conversationId));
	entry?.chat?.end();
	entry?.turn?.end();
};
export const taskSpan = (taskId: Id): Span | undefined => taskSpans.get(String(taskId));
export const setTaskSpan = (taskId: Id, span: Span | undefined): void => {
	if (span === undefined) taskSpans.delete(String(taskId));
	else taskSpans.set(String(taskId), span);
};
