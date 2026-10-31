import { createServer, type IncomingMessage } from "node:http";
import type { AddressInfo } from "node:net";
import { trace } from "@opentelemetry/api";
import { InMemorySpanExporter, type ReadableSpan } from "@opentelemetry/sdk-trace-base";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { resolveTraceConfig, startTracing, type Tracing } from "../src/telemetry-setup.ts";
import { context, DONE, emitFrom, openTestAutodoc, readRows, script, SYNTH_01, type TestAutodoc } from "./support.ts";

const SECRET = "sk-ant-api03-TOPSECRETVALUE";
const LS_SECRET = "lsv2_pt_TOPSECRETVALUE";

const MAP_TWO_TABLES = `
await tools.inspect_pdf({});
const rows = await tools.llm_map({ items: ["table:4:0", "table:9:0"], prompt: "Extract every holding row.", schema: "holding_rows" });
text("mapped " + rows.length);`;

let app: TestAutodoc;
let tracing: Tracing | undefined;
let exporter: InMemorySpanExporter;
const saved = { ...process.env };

beforeEach(() => {
	exporter = new InMemorySpanExporter();
	process.env.AUTODOC_ANTHROPIC_API_KEY = SECRET;
	process.env.AUTODOC_LANGSMITH_API_KEY = LS_SECRET;
	delete process.env.AUTODOC_TRACE_CONTENT;
	tracing = startTracing(undefined, { exporter });
});

afterEach(async () => {
	await app?.close();
	await tracing?.shutdown();
	trace.disable();
	process.env = { ...saved };
});

let lastTraceId: string | undefined;

async function runJob(requestId: string, labels?: Record<string, string>): Promise<ReadableSpan[]> {
	app = await openTestAutodoc({ maxRevisions: 0 });
	app.faux.setResponses([script(MAP_TWO_TABLES), emitFrom(readRows), emitFrom(readRows), script(MAP_TWO_TABLES), DONE]);
	const job = await app.app.submit({ pdfPath: SYNTH_01, target: "holdings", requestId, ...(labels === undefined ? {} : { labels }) }, context);
	lastTraceId = job.traceId;
	await expect(job.wait(context)).rejects.toThrow(/no accepted result/);
	return exporter.getFinishedSpans() as ReadableSpan[];
}

const parentId = (span: ReadableSpan) => span.parentSpanContext?.spanId;
const named = (spans: ReadableSpan[], prefix: string) => spans.filter((span) => span.name.startsWith(prefix));
const parentOf = (spans: ReadableSpan[], span: ReadableSpan) => spans.find((candidate) => candidate.spanContext().spanId === parentId(span));

describe("a traced job", () => {
	it("is one trace: job, agent turns, codemode scripts, tools, sandbox execs and model calls", async () => {
		const spans = await runJob("trace-1");
		const job = named(spans, "job ")[0]!;
		expect(spans.every((span) => span.spanContext().traceId === job.spanContext().traceId)).toBe(true);
		expect(parentId(job)).toBeUndefined();

		const turns = named(spans, "agent turn");
		expect(turns.length).toBeGreaterThanOrEqual(3);
		expect(turns.every((turn) => parentOf(spans, turn) === job)).toBe(true);

		const scripts = named(spans, "codemode script");
		expect(scripts).toHaveLength(2);
		expect(scripts.every((span) => parentOf(spans, span)?.name.startsWith("agent turn"))).toBe(true);

		const mapTools = named(spans, "tool llm_map");
		expect(mapTools).toHaveLength(2);
		expect(mapTools.every((span) => scripts.includes(parentOf(spans, span)!))).toBe(true);

		const modelCalls = named(spans, "llm llm_map");
		expect(modelCalls).toHaveLength(4);
		expect(modelCalls.every((span) => mapTools.includes(parentOf(spans, span)!))).toBe(true);

		const exec = named(spans, "sandbox inspect_pdf")[0]!;
		expect(parentOf(spans, exec)?.name).toBe("tool inspect_pdf");
		expect(exec.attributes).toMatchObject({ "autodoc.exit_code": 0, "autodoc.sandbox.provider": "local", "autodoc.op": "inspect_pdf" });

		const agentCalls = named(spans, "agent model call");
		expect(agentCalls.length).toBe(turns.length);
		expect(agentCalls.every((span) => parentOf(spans, span)?.name.startsWith("agent turn"))).toBe(true);
	}, 120_000);

	it("carries tokens, cost, model, cache hits and job identity", async () => {
		const spans = await runJob("trace-2");
		const job = named(spans, "job ")[0]!;
		expect(job.attributes).toMatchObject({
			"autodoc.request_id": "trace-2",
			"autodoc.doc_id": "synth-01-boxed-fof-asset_class",
			"autodoc.target": "holdings",
			"autodoc.sandbox.provider": "local",
			"autodoc.revisions": 0,
			"autodoc.accepted": false,
		});
		expect(job.attributes["autodoc.scope_hash"]).toMatch(/^[0-9a-f]{16}$/);
		expect(job.attributes["autodoc.usd_cost"]).toEqual(expect.any(Number));

		const modelCalls = named(spans, "llm llm_map");
		const paid = modelCalls.filter((span) => span.attributes["autodoc.cache.hit"] === false);
		const hits = modelCalls.filter((span) => span.attributes["autodoc.cache.hit"] === true);
		expect(paid).toHaveLength(2);
		expect(hits).toHaveLength(2);
		for (const span of paid) {
			expect(span.attributes).toMatchObject({ "langsmith.span.kind": "llm", "gen_ai.operation.name": "chat", "gen_ai.request.model": "faux-1", "gen_ai.system": "faux" });
			expect(span.attributes["gen_ai.usage.input_tokens"]).toEqual(expect.any(Number));
			expect(span.attributes["gen_ai.usage.output_tokens"]).toEqual(expect.any(Number));
			expect(span.attributes["gen_ai.usage.cache_read.input_tokens"]).toEqual(expect.any(Number));
			expect(span.attributes["autodoc.usd_cost"]).toEqual(expect.any(Number));
		}
		expect(hits.every((span) => span.attributes["autodoc.usd_cost"] === 0 && span.attributes["gen_ai.usage.input_tokens"] === undefined)).toBe(true);

		const agent = named(spans, "agent model call")[0]!;
		expect(agent.attributes["gen_ai.request.model"]).toBe("faux-1");
		expect(agent.attributes["gen_ai.usage.total_tokens"]).toEqual(expect.any(Number));
	}, 120_000);

	it("exposes the job's trace id and tags the job span with its labels as LangSmith metadata and tags", async () => {
		const spans = await runJob("trace-labels", { experiment_id: "exp-test-1" });
		const job = named(spans, "job ")[0]!;
		expect(lastTraceId).toMatch(/^[0-9a-f]{32}$/);
		expect(lastTraceId).toBe(job.spanContext().traceId);
		expect(job.attributes).toMatchObject({ "langsmith.metadata.experiment_id": "exp-test-1", "langsmith.span.tags": "experiment_id:exp-test-1" });
	}, 120_000);

	it("marks a failed job as an error, keeping the message out unless AUTODOC_TRACE_CONTENT=1", async () => {
		const spans = await runJob("trace-3");
		const job = named(spans, "job ")[0]!;
		expect(job.status.code).toBe(2);
		expect(job.attributes).toMatchObject({ "error.type": "Error", "autodoc.error.size": expect.any(Number), "autodoc.error.sha": expect.any(String) });
		expect(job.events.some((event) => event.name === "exception")).toBe(false);
		expect(JSON.stringify({ attributes: spans.map((span) => span.attributes), status: spans.map((span) => span.status) })).not.toMatch(/no accepted result/);
	}, 120_000);

	it("records the failed job's exception when AUTODOC_TRACE_CONTENT=1", async () => {
		process.env.AUTODOC_TRACE_CONTENT = "1";
		const job = named(await runJob("trace-3c"), "job ")[0]!;
		expect(job.events.some((event) => event.name === "exception")).toBe(true);
		expect(job.status.message).toMatch(/no accepted result/);
	}, 120_000);

	it("records sizes and hashes but no content unless AUTODOC_TRACE_CONTENT=1", async () => {
		const spans = await runJob("trace-4");
		const keys = new Set(spans.flatMap((span) => Object.keys(span.attributes)));
		for (const key of ["gen_ai.prompt", "gen_ai.completion"]) expect(keys.has(key)).toBe(false);
		expect(named(spans, "llm llm_map")[0]!.attributes).toMatchObject({ "autodoc.prompt.size": expect.any(Number), "autodoc.prompt.sha": expect.any(String) });
		expect(JSON.stringify(spans.map((span) => span.attributes))).not.toContain("Extract every holding row");
		const script = named(spans, "codemode script")[0]!;
		expect(script.attributes["autodoc.script"]).toBeUndefined();
		expect(script.attributes["autodoc.script.size"]).toEqual(expect.any(Number));
	}, 120_000);

	it("records prompts, outputs and scripts when AUTODOC_TRACE_CONTENT=1", async () => {
		process.env.AUTODOC_TRACE_CONTENT = "1";
		const spans = await runJob("trace-5");
		const paid = named(spans, "llm llm_map").find((span) => span.attributes["autodoc.cache.hit"] === false)!;
		expect(paid.attributes["gen_ai.prompt"]).toBe("Extract every holding row.");
		expect(String(paid.attributes["gen_ai.completion"])).toContain("source");
		expect(String(named(spans, "codemode script")[0]!.attributes["autodoc.script"])).toContain("llm_map");
	}, 120_000);

	it.each([undefined, "1"])("never puts a credential in any attribute, event or status (content capture %s)", async (capture) => {
		if (capture !== undefined) process.env.AUTODOC_TRACE_CONTENT = capture;
		const spans = await runJob("trace-secret");
		const dump = JSON.stringify(spans.map((span) => ({ name: span.name, attributes: span.attributes, events: span.events, status: span.status, resource: span.resource.attributes })));
		expect(dump).not.toContain(SECRET);
		expect(dump).not.toContain(LS_SECRET);
		expect(dump).not.toMatch(/sk-ant-|lsv2_|x-api-key|Bearer /i);
	}, 120_000);
});

describe("trace configuration", () => {
	it("is off unless a destination is configured, and --no-trace wins", () => {
		expect(resolveTraceConfig({})).toBeUndefined();
		expect(resolveTraceConfig({ AUTODOC_LANGSMITH_API_KEY: "k" }, false)).toBeUndefined();
		expect(() => resolveTraceConfig({}, true)).toThrow(/AUTODOC_LANGSMITH_API_KEY/);
		expect(resolveTraceConfig({ LANGSMITH_API_KEY: "generic" })).toBeUndefined();
	});

	it("targets LangSmith's OTLP traces path with the key and project headers", () => {
		expect(resolveTraceConfig({ AUTODOC_LANGSMITH_API_KEY: "k" })).toEqual({
			backend: "langsmith",
			url: "https://api.smith.langchain.com/otel/v1/traces",
			headers: { "x-api-key": "k", "Langsmith-Project": "autodoc-etl-eval" },
		});
		const eu = resolveTraceConfig({ AUTODOC_LANGSMITH_API_KEY: "k", AUTODOC_LANGSMITH_ENDPOINT: "https://eu.api.smith.langchain.com/otel/", AUTODOC_LANGSMITH_PROJECT: "p" });
		expect(eu).toMatchObject({ url: "https://eu.api.smith.langchain.com/otel/v1/traces", headers: { "Langsmith-Project": "p" } });
	});

	it("defers to the standard OTLP variables when no LangSmith key is set", () => {
		expect(resolveTraceConfig({ OTEL_EXPORTER_OTLP_ENDPOINT: "http://localhost:4318" })).toEqual({ backend: "otlp-env" });
	});

	it("exports protobuf over HTTP to the configured endpoint with the LangSmith headers, flushed at shutdown", async () => {
		trace.disable();
		await tracing?.shutdown();
		const received: { url?: string; headers: IncomingMessage["headers"]; bytes: number }[] = [];
		const server = createServer((req, res) => {
			const chunks: Buffer[] = [];
			req.on("data", (chunk: Buffer) => chunks.push(chunk));
			req.on("end", () => {
				received.push({ url: req.url, headers: req.headers, bytes: Buffer.concat(chunks).length });
				res.writeHead(200, { "content-type": "application/x-protobuf" }).end();
			});
		});
		await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
		try {
			const port = (server.address() as AddressInfo).port;
			const config = resolveTraceConfig({ AUTODOC_LANGSMITH_API_KEY: "k-test", AUTODOC_LANGSMITH_ENDPOINT: `http://127.0.0.1:${port}/otel` }, true)!;
			const live = startTracing(config);
			trace.getTracer("test").startSpan("one-short-run").end();
			await live.shutdown();
			expect(received).toHaveLength(1);
			expect(received[0]!.url).toBe("/otel/v1/traces");
			expect(received[0]!.headers).toMatchObject({ "x-api-key": "k-test", "langsmith-project": "autodoc-etl-eval", "content-type": "application/x-protobuf" });
			expect(received[0]!.bytes).toBeGreaterThan(0);
		} finally {
			await new Promise((resolve) => server.close(resolve));
		}
		tracing = undefined;
	});
});

describe("untraced jobs", () => {
	it("have no trace id", async () => {
		await tracing?.shutdown();
		trace.disable();
		tracing = undefined;
		await runJob("untraced");
		expect(lastTraceId).toBeUndefined();
	}, 120_000);
});
