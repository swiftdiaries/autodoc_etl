import { createHash } from "node:crypto";
import { type Attributes, context as otel, type Span, SpanStatusCode, trace } from "@opentelemetry/api";
import type { Usage } from "@earendil-works/pi-ai";

type Id = { toString(): string };

/**
 * Library-side tracing: only `@opentelemetry/api`, so every call is a no-op until an SDK is registered
 * (see telemetry-setup.ts). Span attributes follow what LangSmith maps: `langsmith.span.kind`, `gen_ai.*`.
 */
const tracer = () => trace.getTracer("autodoc-etl");

/** Prompts, model output and document text may be real PDF content; they leave the process only on request. */
export const captureContent = (): boolean => process.env.AUTODOC_TRACE_CONTENT === "1";

export const sha = (value: unknown): string =>
	createHash("sha256")
		.update(typeof value === "string" ? value : (JSON.stringify(value) ?? "undefined"))
		.digest("hex")
		.slice(0, 16);

/** Size and hash always; the text itself only under AUTODOC_TRACE_CONTENT=1. */
export function contentAttrs(key: string, value: unknown, contentKey = key): Attributes {
	const text = typeof value === "string" ? value : (JSON.stringify(value) ?? "");
	return { [`${key}.size`]: text.length, [`${key}.sha`]: sha(text), ...(captureContent() ? { [contentKey]: text } : {}) };
}

export type SpanKind = "chain" | "tool" | "llm";

export function startSpan(name: string, kind: SpanKind, attributes: Attributes, parent?: Span): Span {
	const ctx = parent === undefined ? otel.active() : trace.setSpan(otel.active(), parent);
	return tracer().startSpan(name, { attributes: { "langsmith.span.kind": kind, ...attributes } }, ctx);
}

/** Error messages can quote document cells or model output, so they follow the same content gate as prompts. */
/** LangSmith reads `langsmith.metadata.<key>` as run metadata and `langsmith.span.tags` as comma-separated tags. */
export function labelAttrs(labels: Readonly<Record<string, string>> | undefined): Attributes {
	if (labels === undefined) return {};
	const entries = Object.entries(labels);
	if (entries.length === 0) return {};
	return {
		...Object.fromEntries(entries.map(([key, value]) => [`langsmith.metadata.${key}`, value])),
		"langsmith.span.tags": entries.map(([key, value]) => `${key}:${value}`).join(","),
	};
}

/** The span's trace id, or undefined when no tracer is registered (the no-op span's id is all zeros). */
export function traceIdOf(span: Span): string | undefined {
	const { traceId } = span.spanContext();
	return /^0+$/.test(traceId) ? undefined : traceId;
}

export function failSpan(span: Span, error: unknown): void {
	const name = error instanceof Error ? error.name : "Error";
	const message = error instanceof Error ? error.message : String(error);
	if (captureContent()) {
		span.recordException(error instanceof Error ? error : new Error(message));
		span.setStatus({ code: SpanStatusCode.ERROR, message });
		return;
	}
	span.setAttributes({ "error.type": name, ...contentAttrs("autodoc.error", message) });
	span.setStatus({ code: SpanStatusCode.ERROR, message: name });
}

/** Run `fn` with `span` active (so nested `inSpan` calls parent to it), end it, and mark failures. */
export async function inSpan<T>(span: Span, fn: (span: Span) => Promise<T>): Promise<T> {
	try {
		return await otel.with(trace.setSpan(otel.active(), span), () => fn(span));
	} catch (error) {
		failSpan(span, error);
		throw error;
	} finally {
		span.end();
	}
}

export const withSpan = <T>(name: string, kind: SpanKind, attributes: Attributes, fn: (span: Span) => Promise<T>, parent?: Span): Promise<T> =>
	inSpan(startSpan(name, kind, attributes, parent), fn);

export function usageAttrs(usage: Usage | undefined): Attributes {
	if (usage === undefined) return {};
	return {
		"gen_ai.usage.input_tokens": usage.input,
		"gen_ai.usage.output_tokens": usage.output,
		"gen_ai.usage.total_tokens": usage.totalTokens,
		"gen_ai.usage.cache_read.input_tokens": usage.cacheRead,
		"gen_ai.usage.cache_write.input_tokens": usage.cacheWrite,
		"autodoc.usd_cost": usage.cost.total,
	};
}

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
