import type { Client } from "langsmith";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { startTracing, type Tracing } from "../src/telemetry-setup.ts";
import { createModels } from "@earendil-works/pi-ai";
import { context, doneAfter, emitFrom, openTestAutodoc, script, SYNTH_01, type TestAutodoc } from "./support.ts";

const MAP_ONE_TABLE = `
await tools.inspect_pdf({});
const out = await tools.llm_map({ items: ["table:4:0"], prompt: "rows", schema: "holding_rows" });
text(JSON.stringify(out.map((r) => r.error ?? "ok")));`;

interface Run {
	id: string;
	name: string;
	outputs?: Record<string, any>;
	error?: string;
	meta: Record<string, any>;
}

class FakeClient {
	readonly runs = new Map<string, any>();
	async createRun(run: Record<string, any>): Promise<void> {
		this.runs.set(run.id, structuredClone(run));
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

const SPENT = 0.5;
let app: TestAutodoc;
let tracing: Tracing | undefined;
let fake: FakeClient;
const saved = { ...process.env };

beforeEach(() => {
	fake = new FakeClient();
	process.env.LANGSMITH_API_KEY = "lsv2_pt_TEST";
	tracing = startTracing(undefined, { client: fake as unknown as Client });
});

afterEach(async () => {
	await app?.close();
	await tracing?.shutdown();
	process.env = { ...saved };
});

/** The faux provider prices every answer at zero, so give each model response a real cost. */
function priceResponses(models: any): any {
	return new Proxy(models, {
		get(target, key) {
			const value = target[key];
			if (key !== "complete") return typeof value === "function" ? value.bind(target) : value;
			return async (...args: unknown[]) => {
				const response = await value.apply(target, args);
				return { ...response, usage: { ...response.usage, cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: SPENT } } };
			};
		},
	});
}

const named = (runs: Run[], prefix: string) => runs.filter((run) => run.name.startsWith(prefix));

describe("tokens spent on a rejected answer", () => {
	it("still reach the failed llm run and the op's summed usage", async () => {
		const probe = await openTestAutodoc();
		const models = createModels();
		models.setProvider(probe.faux.provider);
		app = await openTestAutodoc({ maxRevisions: 0, models: priceResponses(models) });
		const seen: { output?: string } = {};
		probe.faux.setResponses([script(MAP_ONE_TABLE), emitFrom(() => ({ rows: "not a list" })), doneAfter(seen)]);
		const job = await app.app.submit({ pdfPath: SYNTH_01, target: "holdings", requestId: "usage-on-failure" }, context);
		await expect(job.wait(context)).rejects.toThrow(/no accepted result/);
		await tracing?.shutdown();
		await probe.close();
		expect(seen.output).toContain("model output does not match schema holding_rows");

		const runs = fake.all();
		const [call] = named(runs, "llm llm_map");
		expect(call?.error).toBeDefined();
		expect(call?.outputs?.usage_metadata).toMatchObject({ input_tokens: expect.any(Number), total_tokens: expect.any(Number) });
		expect(call!.outputs!.usage_metadata.total_tokens).toBeGreaterThan(0);
		expect(call?.meta["autodoc.usd_cost"]).toBe(SPENT);

		// The op's summed usage, which feeds its summary line, carries the failed call's spend.
		const [tool] = named(runs, "tool llm_map");
		expect(tool?.meta["autodoc.usd_cost"]).toBe(SPENT);
	}, 120_000);
});
