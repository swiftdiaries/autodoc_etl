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

export type ContentMode = "none" | "masked" | "full";

const warned = new Set<string>();
function warnOnce(key: string, message: string): void {
	if (warned.has(key)) return;
	warned.add(key);
	console.error(message);
}

/**
 * How much run content leaves the process, read from AUTODOC_TRACE_CONTENT on every call. Unset, "0" and "off" record
 * none; "1" and "full" record raw values; "masked" and any unrecognised value record structure only. Production
 * (AUTODOC_ENV or NODE_ENV) never records raw values: "full" is downgraded to "masked".
 */
export function contentMode(): ContentMode {
	const raw = process.env.AUTODOC_TRACE_CONTENT?.trim().toLowerCase();
	if (raw === undefined || raw === "" || raw === "0" || raw === "off") return "none";
	if (raw === "1" || raw === "full") {
		if (process.env.AUTODOC_ENV === "production" || process.env.NODE_ENV === "production") {
			warnOnce("production", "AUTODOC_TRACE_CONTENT=full is not allowed in production; tracing masked content instead");
			return "masked";
		}
		return "full";
	}
	if (raw !== "masked") warnOnce(`unknown:${raw}`, `AUTODOC_TRACE_CONTENT=${raw} is not recognised; tracing masked content (use off, masked or full)`);
	return "masked";
}

/** True when any content is recorded, masked or not. */
export const captureContent = (): boolean => contentMode() !== "none";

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

const MASK_MAX_DEPTH = 12;
const MASK_MAX_NODES = 2000;

/** Placeholder for a string: its length and a short hash, so equal values match across runs without being readable. */
export const maskString = (value: string): string => `«str:${value.length}:${sha(value).slice(0, 8)}»`;

/**
 * Keeps what helps debugging (object keys, array lengths, booleans, null) and replaces strings and numbers with
 * placeholders. Depth and node count are capped, so a huge value cannot flood a trace.
 */
export function maskContent(value: unknown): unknown {
	let budget = MASK_MAX_NODES;
	const walk = (node: unknown, depth: number): unknown => {
		if (node === null || typeof node === "boolean") return node;
		if (node === undefined) return undefined;
		if (typeof node === "string") return maskString(node);
		if (typeof node === "number" || typeof node === "bigint") return "«num»";
		if (typeof node !== "object") return `«${typeof node}»`;
		if (depth >= MASK_MAX_DEPTH || budget <= 0) return "«truncated»";
		if (Array.isArray(node)) {
			const items: unknown[] = [];
			for (const item of node) {
				if (--budget <= 0) break;
				items.push(walk(item, depth + 1));
			}
			if (items.length < node.length) items.push(`«+${node.length - items.length} more»`);
			return items;
		}
		const out: Record<string, unknown> = {};
		for (const [key, item] of Object.entries(node)) {
			if (--budget <= 0) {
				out["«truncated»"] = true;
				break;
			}
			out[key] = walk(item, depth + 1);
		}
		return out;
	};
	return walk(value, 0);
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

	private readonly run: RunTree | undefined;

	constructor(run: RunTree | undefined) {
		this.run = run;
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

	/** What went in and came out: raw under AUTODOC_TRACE_CONTENT=full, masked under "masked", dropped otherwise. */
	content(io: { input?: unknown; output?: unknown }): void {
		const mode = contentMode();
		if (mode === "none") return;
		const shown = mode === "full" ? (value: unknown) => value : maskContent;
		if (io.input !== undefined) this.inputs.input = shown(io.input);
		if (io.output !== undefined) this.outputs.output = shown(io.output);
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
		const mode = contentMode();
		this.error = mode === "full" ? message : mode === "masked" ? `${name}: ${maskString(message)}` : name;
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
/** `turns` is how many model answers the conversation already holds, so a resumed job numbers its turns on from there. */
export const openJobTrace = (conversationId: Id, job: Span, turns = 0): JobTrace => {
	const entry: JobTrace = { job, turns, revision: 0 };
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
