import { trace } from "@opentelemetry/api";
import { OTLPTraceExporter } from "@opentelemetry/exporter-trace-otlp-proto";
import { LangSmithOTLPTraceExporter } from "langsmith/experimental/otel/exporter";
import { resourceFromAttributes } from "@opentelemetry/resources";
import { NodeTracerProvider } from "@opentelemetry/sdk-trace-node";
import { BatchSpanProcessor, type SpanExporter, SimpleSpanProcessor } from "@opentelemetry/sdk-trace-base";

export const LANGSMITH_KEY_VAR = "AUTODOC_LANGSMITH_API_KEY";
/** OTLP/HTTP base; the exporter needs the full signal path, appended below. */
export const LANGSMITH_DEFAULT_ENDPOINT = "https://api.smith.langchain.com/otel";
export const LANGSMITH_DEFAULT_PROJECT = "autodoc-etl-eval";

export type TraceConfig = { backend: "langsmith"; url: string; headers: Record<string, string> } | { backend: "otlp-env" };

/**
 * Where spans go. `flag` is --trace (true), --no-trace (false) or absent. Absent turns tracing on only when a
 * destination is configured: AUTODOC_LANGSMITH_API_KEY (LangSmith, so the generic LANGSMITH_API_KEY other apps use is
 * not needed) or the standard OTEL_EXPORTER_OTLP_* variables (any other backend).
 */
export function resolveTraceConfig(env: Record<string, string | undefined>, flag?: boolean): TraceConfig | undefined {
	if (flag === false) return undefined;
	const key = env[LANGSMITH_KEY_VAR]?.trim();
	if (key) {
		const base = (env.AUTODOC_LANGSMITH_ENDPOINT?.trim() || LANGSMITH_DEFAULT_ENDPOINT).replace(/\/+$/, "");
		return {
			backend: "langsmith",
			url: base.endsWith("/v1/traces") ? base : `${base}/v1/traces`,
			headers: { "x-api-key": key, "Langsmith-Project": env.AUTODOC_LANGSMITH_PROJECT?.trim() || LANGSMITH_DEFAULT_PROJECT },
		};
	}
	if (env.OTEL_EXPORTER_OTLP_ENDPOINT || env.OTEL_EXPORTER_OTLP_TRACES_ENDPOINT) return { backend: "otlp-env" };
	if (flag === true) throw new Error(`--trace needs ${LANGSMITH_KEY_VAR} or OTEL_EXPORTER_OTLP_ENDPOINT`);
	return undefined;
}

export interface Tracing {
	/** Flushes pending spans, then stops the provider. Safe to call twice. */
	shutdown(): Promise<void>;
}

/** Registers the global provider. `exporter` replaces the network exporter (tests) and exports each span at once. */
export function startTracing(config: TraceConfig | undefined, options: { exporter?: SpanExporter; serviceName?: string } = {}): Tracing {
	if (config === undefined && options.exporter === undefined) return { shutdown: async () => {} };
	// The SDK's exporter drops every span unless LANGSMITH_TRACING=true; setting it here means the user never needs that generic variable.
	if (config?.backend === "langsmith") process.env.LANGSMITH_TRACING = "true";
	const exporter =
		options.exporter ??
		(config?.backend === "langsmith"
			? new LangSmithOTLPTraceExporter({ url: config.url, headers: config.headers, projectName: config.headers["Langsmith-Project"] })
			: new OTLPTraceExporter());
	const provider = new NodeTracerProvider({
		resource: resourceFromAttributes({ "service.name": options.serviceName ?? "autodoc-etl" }),
		spanProcessors: [options.exporter === undefined ? new BatchSpanProcessor(exporter) : new SimpleSpanProcessor(exporter)],
	});
	provider.register();
	let done: Promise<void> | undefined;
	return {
		shutdown() {
			done ??= provider.shutdown().finally(() => trace.disable());
			return done;
		},
	};
}
