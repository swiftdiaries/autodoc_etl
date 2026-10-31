import { Client } from "langsmith";
import { enableTracing, settleTraces } from "./telemetry.ts";

export const LANGSMITH_KEY_VAR = "LANGSMITH_API_KEY";
export const LANGSMITH_DEFAULT_ENDPOINT = "https://api.smith.langchain.com";
export const LANGSMITH_DEFAULT_PROJECT = "autodoc-etl-eval";

export interface TraceConfig {
	apiUrl: string;
	apiKey: string;
	project: string;
}

/**
 * Where runs go. `flag` is --trace (true), --no-trace (false) or absent. Absent turns tracing on only when
 * LANGSMITH_API_KEY is set, with LANGSMITH_ENDPOINT and LANGSMITH_PROJECT overriding the defaults.
 */
export function resolveTraceConfig(env: Record<string, string | undefined>, flag?: boolean): TraceConfig | undefined {
	if (flag === false) return undefined;
	const apiKey = env[LANGSMITH_KEY_VAR]?.trim();
	if (!apiKey) {
		if (flag === true) throw new Error(`--trace needs ${LANGSMITH_KEY_VAR}`);
		return undefined;
	}
	return {
		apiUrl: (env.LANGSMITH_ENDPOINT?.trim() || LANGSMITH_DEFAULT_ENDPOINT).replace(/\/+$/, ""),
		apiKey,
		project: env.LANGSMITH_PROJECT?.trim() || LANGSMITH_DEFAULT_PROJECT,
	};
}

export interface Tracing {
	/** Waits for pending runs to reach LangSmith, then turns tracing off. Safe to call twice. */
	shutdown(): Promise<void>;
}

/** Turns tracing on. `client` replaces the network client (tests). */
export function startTracing(config: TraceConfig | undefined, options: { client?: Client; project?: string } = {}): Tracing {
	const client = options.client ?? (config === undefined ? undefined : new Client({ apiUrl: config.apiUrl, apiKey: config.apiKey }));
	if (client === undefined) return { shutdown: async () => {} };
	enableTracing({ client, project: options.project ?? config?.project ?? LANGSMITH_DEFAULT_PROJECT });
	let done: Promise<void> | undefined;
	return {
		shutdown() {
			done ??= settleTraces().finally(() => enableTracing(undefined));
			return done;
		},
	};
}
