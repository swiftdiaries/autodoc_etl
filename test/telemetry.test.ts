import type { Client } from "langsmith";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { EXTRACT_PROMPTS, extractPrompt } from "../src/ops/llm-ops.ts";
import { resolveTraceConfig, startTracing, type Tracing } from "../src/telemetry-setup.ts";
import { context, DONE, emitFrom, openTestAutodoc, readRows, script, SYNTH_01, type TestAutodoc } from "./support.ts";

const SECRET = "sk-ant-api03-TOPSECRETVALUE";
const LS_SECRET = "lsv2_pt_TOPSECRETVALUE";

const MAP_TWO_TABLES = `
await tools.inspect_pdf({});
const rows = await tools.llm_map({ items: ["table:4:0", "table:9:0"], schema: "holding_rows" });
text("mapped " + rows.length);`;

interface Run {
	id: string;
	name: string;
	run_type: string;
	trace_id: string;
	parent_run_id?: string;
	inputs: Record<string, any>;
	outputs?: Record<string, any>;
	error?: string;
	tags?: string[];
	extra?: { metadata?: Record<string, any> };
	meta: Record<string, any>;
}

/** Stands in for the LangSmith client: merges each run's create and patch payloads, the way the service does. */
class FakeClient {
	readonly runs = new Map<string, Run>();
	async createRun(run: Record<string, any>): Promise<void> {
		// Snapshot like the real client, which serializes at send time: later mutations of the RunTree must not leak in.
		this.runs.set(run.id, { ...structuredClone(run), meta: {} } as Run);
	}
	async updateRun(id: string, patch: Record<string, any>): Promise<void> {
		const run = this.runs.get(id)!;
		const { extra, ...rest } = structuredClone(patch);
		Object.assign(run, rest, { extra: { metadata: { ...run.extra?.metadata, ...extra?.metadata } } });
	}
	async awaitPendingTraceBatches(): Promise<void> {}
	all(): Run[] {
		return [...this.runs.values()].map((run) => ({ ...run, meta: run.extra?.metadata ?? {} }));
	}
}

let app: TestAutodoc;
let tracing: Tracing | undefined;
let fake: FakeClient;
const saved = { ...process.env };

beforeEach(() => {
	fake = new FakeClient();
	process.env.AUTODOC_ANTHROPIC_API_KEY = SECRET;
	process.env.LANGSMITH_API_KEY = LS_SECRET;
	delete process.env.AUTODOC_TRACE_CONTENT;
	tracing = startTracing(undefined, { client: fake as unknown as Client });
});

afterEach(async () => {
	await app?.close();
	await tracing?.shutdown();
	process.env = { ...saved };
});

let lastTraceId: string | undefined;

async function runJob(requestId: string, labels?: Record<string, string>): Promise<Run[]> {
	app = await openTestAutodoc({ maxRevisions: 0 });
	app.faux.setResponses([script(MAP_TWO_TABLES), emitFrom(readRows), emitFrom(readRows), script(MAP_TWO_TABLES), DONE]);
	const job = await app.app.submit({ pdfPath: SYNTH_01, target: "holdings", requestId, ...(labels === undefined ? {} : { labels }) }, context);
	lastTraceId = job.traceId;
	await expect(job.wait(context)).rejects.toThrow(/no accepted result/);
	await tracing?.shutdown();
	return fake.all();
}

const named = (runs: Run[], prefix: string) => runs.filter((run) => run.name.startsWith(prefix));
const parentOf = (runs: Run[], run: Run) => runs.find((candidate) => candidate.id === run.parent_run_id);

describe("a traced job", () => {
	it("is one trace: job, agent turns, codemode scripts, tools, sandbox execs and model calls", async () => {
		const runs = await runJob("trace-1");
		const job = named(runs, "job ")[0]!;
		expect(runs.every((run) => run.trace_id === job.trace_id)).toBe(true);
		expect(job.parent_run_id).toBeUndefined();

		const turns = named(runs, "agent turn");
		expect(turns.length).toBeGreaterThanOrEqual(3);
		expect(turns.every((turn) => parentOf(runs, turn) === job)).toBe(true);

		const scripts = named(runs, "codemode script");
		expect(scripts).toHaveLength(2);
		expect(scripts.every((run) => parentOf(runs, run)?.name.startsWith("agent turn"))).toBe(true);

		const mapTools = named(runs, "tool llm_map");
		expect(mapTools).toHaveLength(2);
		expect(mapTools.every((run) => scripts.includes(parentOf(runs, run)!))).toBe(true);

		const modelCalls = named(runs, "llm llm_map");
		expect(modelCalls).toHaveLength(4);
		expect(modelCalls.every((run) => mapTools.includes(parentOf(runs, run)!))).toBe(true);

		const exec = named(runs, "sandbox inspect_pdf")[0]!;
		expect(parentOf(runs, exec)?.name).toBe("tool inspect_pdf");
		expect(exec.meta).toMatchObject({ "autodoc.exit_code": 0, "autodoc.sandbox.provider": "local", "autodoc.op": "inspect_pdf" });

		const agentCalls = named(runs, "agent model call");
		expect(agentCalls.length).toBe(turns.length);
		expect(agentCalls.every((run) => parentOf(runs, run)?.name.startsWith("agent turn"))).toBe(true);
	}, 120_000);

	it("carries tokens, cost, model, cache hits and job identity", async () => {
		const runs = await runJob("trace-2");
		const job = named(runs, "job ")[0]!;
		expect(job.meta).toMatchObject({
			"autodoc.request_id": "trace-2",
			"autodoc.doc_id": "synth-01-boxed-fof-asset_class",
			"autodoc.target": "holdings",
			"autodoc.sandbox.provider": "local",
			"autodoc.revisions": 0,
			"autodoc.accepted": false,
		});
		expect(job.meta["autodoc.scope_hash"]).toMatch(/^[0-9a-f]{16}$/);
		expect(job.meta["autodoc.usd_cost"]).toEqual(expect.any(Number));

		const modelCalls = named(runs, "llm llm_map");
		const paid = modelCalls.filter((run) => run.meta["autodoc.cache.hit"] === false);
		const hits = modelCalls.filter((run) => run.meta["autodoc.cache.hit"] === true);
		expect(paid).toHaveLength(2);
		expect(hits).toHaveLength(2);
		for (const run of paid) {
			expect(run).toMatchObject({ run_type: "llm" });
			expect(run.meta).toMatchObject({ ls_model_name: "faux-1", ls_provider: "faux", "autodoc.usd_cost": expect.any(Number) });
			expect(run.outputs?.usage_metadata).toMatchObject({ input_tokens: expect.any(Number), output_tokens: expect.any(Number), input_token_details: { cache_read: expect.any(Number) } });
		}
		expect(hits.every((run) => run.meta["autodoc.usd_cost"] === 0 && run.outputs?.usage_metadata === undefined)).toBe(true);

		const agent = named(runs, "agent model call")[0]!;
		expect(agent.meta.ls_model_name).toBe("faux-1");
		expect(agent.outputs?.usage_metadata.total_tokens).toEqual(expect.any(Number));
	}, 120_000);

	it("exposes the job's trace id and tags the job with its labels as metadata and tags", async () => {
		const runs = await runJob("trace-labels", { experiment_id: "exp-test-1" });
		const job = named(runs, "job ")[0]!;
		expect(lastTraceId).toMatch(/^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/);
		expect(lastTraceId).toBe(job.trace_id);
		expect(job.meta.experiment_id).toBe("exp-test-1");
		expect(job.tags).toContain("experiment_id:exp-test-1");
	}, 120_000);

	it("marks a failed job as an error, keeping the message out unless AUTODOC_TRACE_CONTENT=1", async () => {
		const runs = await runJob("trace-3");
		const job = named(runs, "job ")[0]!;
		expect(job.error).toBe("Error");
		expect(job.meta).toMatchObject({ "error.type": "Error", "autodoc.error.size": expect.any(Number), "autodoc.error.sha": expect.any(String) });
		expect(JSON.stringify(runs)).not.toMatch(/no accepted result/);
	}, 120_000);

	it("records the failed job's message when AUTODOC_TRACE_CONTENT=1", async () => {
		process.env.AUTODOC_TRACE_CONTENT = "1";
		const job = named(await runJob("trace-3c"), "job ")[0]!;
		expect(job.error).toMatch(/no accepted result/);
	}, 120_000);

	it("records sizes and hashes but no inputs or outputs unless AUTODOC_TRACE_CONTENT=1", async () => {
		const runs = await runJob("trace-4");
		expect(runs.every((run) => run.inputs.input === undefined && run.outputs?.output === undefined)).toBe(true);
		expect(named(runs, "llm llm_map")[0]!.meta).toMatchObject({ "autodoc.prompt.size": expect.any(Number), "autodoc.prompt.sha": expect.any(String) });
		expect(JSON.stringify(runs)).not.toContain(EXTRACT_PROMPTS.holding_rows);
		expect(named(runs, "codemode script")[0]!.meta["autodoc.script.size"]).toEqual(expect.any(Number));
	}, 120_000);

	it("records inputs and outputs on every layer when AUTODOC_TRACE_CONTENT=1", async () => {
		process.env.AUTODOC_TRACE_CONTENT = "1";
		const runs = await runJob("trace-5");
		const paid = named(runs, "llm llm_map").find((run) => run.meta["autodoc.cache.hit"] === false)!;
		expect(paid.inputs.input.prompt).toBe(extractPrompt("holding_rows", undefined, undefined));
		expect(JSON.stringify(paid.outputs?.output)).toContain("source");
		expect(named(runs, "codemode script")[0]!.inputs.input.code).toContain("llm_map");
		expect(named(runs, "job ")[0]!.inputs.input).toEqual(expect.any(String));
		expect(named(runs, "agent model call")[0]!.inputs.input).toBeDefined();
		expect(named(runs, "agent model call")[0]!.outputs?.output).toBeDefined();
		expect(named(runs, "tool llm_map")[0]!.inputs.input).toBeDefined();
	}, 120_000);

	it.each([undefined, "1"])("never puts a credential in any run (content capture %s)", async (capture) => {
		if (capture !== undefined) process.env.AUTODOC_TRACE_CONTENT = capture;
		const dump = JSON.stringify(await runJob("trace-secret"));
		expect(dump).not.toContain(SECRET);
		expect(dump).not.toContain(LS_SECRET);
		expect(dump).not.toMatch(/sk-ant-|lsv2_|x-api-key|Bearer /i);
	}, 120_000);
});

describe("trace readability", () => {
	it.each([undefined, "1"])("records each sandbox op's result only under the content gate (capture %s)", async (capture) => {
		if (capture !== undefined) process.env.AUTODOC_TRACE_CONTENT = capture;
		const exec = named(await runJob("trace-sb"), "sandbox inspect_pdf")[0]!;
		if (capture === undefined) expect(exec.outputs?.output).toBeUndefined();
		else expect(exec.outputs?.output).toMatchObject({ pageCount: expect.any(Number) });
	}, 120_000);

	it.each([undefined, "1"])("gives each agent turn an input and output only under the content gate (capture %s)", async (capture) => {
		if (capture !== undefined) process.env.AUTODOC_TRACE_CONTENT = capture;
		const turns = named(await runJob("trace-turn"), "agent turn");
		if (capture === undefined) {
			expect(turns.every((turn) => turn.inputs.input === undefined && turn.outputs?.output === undefined)).toBe(true);
			return;
		}
		expect(turns.every((turn) => turn.inputs.input !== undefined && turn.outputs?.output !== undefined)).toBe(true);
		expect(turns[0]!.outputs!.output.toolCalls).toContain("codemode");
		expect(turns.some((turn) => turn.outputs!.output.text === "done")).toBe(true);
	}, 120_000);

	it("shows the system prompt and tool names on the agent model call", async () => {
		process.env.AUTODOC_TRACE_CONTENT = "1";
		const call = named(await runJob("trace-sys"), "agent model call")[0]!;
		expect(call.inputs.input[0].role).toBe("system");
		expect(call.meta["autodoc.tools"]).toEqual(expect.arrayContaining(["codemode"]));
	}, 120_000);

	it("marks a resubmitted request as resumed, links the earlier trace and continues turn numbering", async () => {
		app = await openTestAutodoc({ maxRevisions: 0 });
		app.faux.setResponses([script(MAP_TWO_TABLES), emitFrom(readRows), emitFrom(readRows), script(MAP_TWO_TABLES), DONE, DONE, DONE]);
		const request = { pdfPath: SYNTH_01, target: "holdings" as const, requestId: "trace-resume" };
		const first = await app.app.submit(request, context);
		await expect(first.wait(context)).rejects.toThrow();
		const answered = (await first.stats(context)).turns;
		const second = await app.app.submit(request, context);
		await expect(second.wait(context)).rejects.toThrow();
		await tracing?.shutdown();
		const jobs = named(fake.all(), "job ");
		expect(jobs).toHaveLength(2);
		const a = jobs.find((job) => job.trace_id === first.traceId)!;
		const b = jobs.find((job) => job.trace_id !== first.traceId)!;
		expect(a.meta["autodoc.resumed"]).toBeUndefined();
		expect(b.meta).toMatchObject({ "autodoc.resumed": true, "autodoc.resumed_turns": answered, "autodoc.prior_trace_ids": [first.traceId] });
		const later = named(fake.all(), "agent turn").filter((turn) => turn.trace_id === b.trace_id);
		for (const turn of later) expect(turn.meta["autodoc.turn"]).toBeGreaterThan(answered);
	}, 120_000);
});

describe("trace configuration", () => {
	it("is off unless a key is configured, and --no-trace wins", () => {
		expect(resolveTraceConfig({})).toBeUndefined();
		expect(resolveTraceConfig({ LANGSMITH_API_KEY: "k" }, false)).toBeUndefined();
		expect(() => resolveTraceConfig({}, true)).toThrow(/LANGSMITH_API_KEY/);
	});

	it("targets the LangSmith API with the key and project, defaulting both endpoint and project", () => {
		expect(resolveTraceConfig({ LANGSMITH_API_KEY: "k" })).toEqual({ apiUrl: "https://api.smith.langchain.com", apiKey: "k", project: "autodoc-etl-eval" });
		const eu = resolveTraceConfig({ LANGSMITH_API_KEY: "k", LANGSMITH_ENDPOINT: "https://eu.api.smith.langchain.com/", LANGSMITH_PROJECT: "p" });
		expect(eu).toMatchObject({ apiUrl: "https://eu.api.smith.langchain.com", project: "p" });
	});

	it("files runs under the configured project", async () => {
		await tracing?.shutdown();
		const client = new FakeClient();
		tracing = startTracing(undefined, { client: client as unknown as Client, project: "elsewhere" });
		await runJob("trace-project");
		expect(named(fake.all(), "job ")).toHaveLength(0);
		expect(named(client.all(), "job ")[0]).toMatchObject({ session_name: "elsewhere" });
	}, 120_000);
});

describe("untraced jobs", () => {
	it("have no trace id", async () => {
		await tracing?.shutdown();
		tracing = undefined;
		await runJob("untraced");
		expect(lastTraceId).toBeUndefined();
	}, 120_000);
});
