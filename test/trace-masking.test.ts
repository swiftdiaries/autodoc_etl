import type { Client } from "langsmith";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { startTracing, type Tracing } from "../src/telemetry-setup.ts";
import { sha, startSpan } from "../src/telemetry.ts";

const FUND = "Blackstone Real Estate Partners X";
const PERSON = "Jane Q. Doe";
const AMOUNT = 48213907.55;
const OTHER_AMOUNT = 1234567;

interface Run {
	id: string;
	inputs: Record<string, any>;
	outputs?: Record<string, any>;
	error?: string;
	extra?: { metadata?: Record<string, any> };
}

class FakeClient {
	readonly runs = new Map<string, Run>();
	async createRun(run: Record<string, any>): Promise<void> {
		this.runs.set(run.id, structuredClone(run) as Run);
	}
	async updateRun(id: string, patch: Record<string, any>): Promise<void> {
		const run = this.runs.get(id)!;
		const { extra, ...rest } = structuredClone(patch);
		Object.assign(run, rest, { extra: { metadata: { ...run.extra?.metadata, ...extra?.metadata } } });
	}
	async awaitPendingTraceBatches(): Promise<void> {}
}

const sample = () => ({
	fund: FUND,
	investors: [{ name: PERSON, commitment: AMOUNT }, { name: PERSON, commitment: OTHER_AMOUNT }],
	active: true,
	closed: false,
	note: null,
	nested: { total: AMOUNT },
});

const saved = { ...process.env };
let fake: FakeClient;
let tracing: Tracing;
let stderr: ReturnType<typeof vi.spyOn>;

beforeEach(() => {
	fake = new FakeClient();
	for (const key of ["AUTODOC_TRACE_CONTENT", "AUTODOC_ENV", "NODE_ENV"]) delete process.env[key];
	tracing = startTracing(undefined, { client: fake as unknown as Client });
	stderr = vi.spyOn(console, "error").mockImplementation(() => {});
});

afterEach(async () => {
	await tracing.shutdown();
	stderr.mockRestore();
	process.env = { ...saved };
});

/** Records one span's content and failure, ends it, and returns the single run. */
async function record(io: { input?: unknown; output?: unknown }, error?: unknown): Promise<Run> {
	const span = startSpan("probe", "chain", { "doc.kind": "fund" });
	span.content(io);
	span.usage({ input: 1234, output: 567, totalTokens: 1801, cacheRead: 11, cacheWrite: 22, cost: { total: 0.0421 } } as never);
	if (error !== undefined) span.fail(error);
	span.end();
	await tracing.shutdown();
	return [...fake.runs.values()][0]!;
}

const dump = (run: Run) => JSON.stringify(run);

describe("trace content modes", () => {
	it("records no inputs or outputs by default, for unset, 0 and off", async () => {
		for (const value of [undefined, "0", "off"]) {
			if (value === undefined) delete process.env.AUTODOC_TRACE_CONTENT;
			else process.env.AUTODOC_TRACE_CONTENT = value;
			fake.runs.clear();
			tracing = startTracing(undefined, { client: fake as unknown as Client });
			const run = await record({ input: sample(), output: sample() }, new Error(`bad ${FUND}`));
			expect(run.inputs.input).toBeUndefined();
			expect(run.outputs?.output).toBeUndefined();
			expect(run.error).toBe("Error");
			expect(dump(run)).not.toContain(FUND);
		}
	});

	it("keeps structure and replaces strings and numbers when masked", async () => {
		process.env.AUTODOC_TRACE_CONTENT = "masked";
		const run = await record({ input: sample(), output: [FUND, 7] });
		const input = run.inputs.input;
		expect(Object.keys(input)).toEqual(["fund", "investors", "active", "closed", "note", "nested"]);
		expect(input.investors).toHaveLength(2);
		expect(input.active).toBe(true);
		expect(input.closed).toBe(false);
		expect(input.note).toBeNull();
		expect(input.fund).toBe(`«str:${FUND.length}:${sha(FUND).slice(0, 8)}»`);
		expect(input.investors[0].commitment).toBe("«num»");
		expect(input.investors[0].name).toBe(input.investors[1].name);
		expect(run.outputs?.output).toEqual([`«str:${FUND.length}:${sha(FUND).slice(0, 8)}»`, "«num»"]);
	});

	it("leaks no raw string or number anywhere in the serialized run when masked", async () => {
		process.env.AUTODOC_TRACE_CONTENT = "masked";
		const run = await record({ input: sample(), output: sample() }, new Error(`cannot parse ${FUND} for ${PERSON}: ${AMOUNT}`));
		const text = dump(run);
		for (const secret of [FUND, PERSON, String(AMOUNT), String(OTHER_AMOUNT), "Blackstone"]) expect(text).not.toContain(secret);
	});

	it("masks the error message as ErrorName: placeholder", async () => {
		process.env.AUTODOC_TRACE_CONTENT = "masked";
		const message = `cannot parse ${FUND}`;
		const run = await record({}, new TypeError(message));
		expect(run.error).toBe(`Error: «str:${message.length}:${sha(message).slice(0, 8)}»`.replace("Error", "TypeError"));
		expect(run.extra?.metadata?.["error.type"]).toBe("TypeError");
	});

	it("is deterministic: equal values mask equally across calls", async () => {
		process.env.AUTODOC_TRACE_CONTENT = "masked";
		const a = await record({ input: sample() });
		fake.runs.clear();
		tracing = startTracing(undefined, { client: fake as unknown as Client });
		const b = await record({ input: sample() });
		expect(a.inputs.input).toEqual(b.inputs.input);
	});

	it("caps depth and size instead of walking without bound", async () => {
		process.env.AUTODOC_TRACE_CONTENT = "masked";
		let deep: unknown = FUND;
		for (let i = 0; i < 200; i++) deep = { next: deep };
		const wide = Array.from({ length: 10_000 }, (_, i) => `row ${i} ${PERSON}`);
		const run = await record({ input: deep, output: wide });
		const text = dump(run);
		expect(text).not.toContain(FUND);
		expect(text).not.toContain(PERSON);
		expect(text.length).toBeLessThan(500_000);
		expect(run.outputs?.output.length).toBeLessThan(10_000);
	});

	it("records raw content and the raw error under 1 and full", async () => {
		for (const value of ["1", "full"]) {
			process.env.AUTODOC_TRACE_CONTENT = value;
			fake.runs.clear();
			tracing = startTracing(undefined, { client: fake as unknown as Client });
			const run = await record({ input: sample(), output: "out" }, new Error(`bad ${FUND}`));
			expect(run.inputs.input).toEqual(sample());
			expect(run.outputs?.output).toBe("out");
			expect(run.error).toBe(`bad ${FUND}`);
		}
	});

	it("downgrades full to masked in production, warning once", async () => {
		for (const env of [{ AUTODOC_ENV: "production" }, { NODE_ENV: "production" }]) {
			process.env = { ...saved, AUTODOC_TRACE_CONTENT: "full", ...env };
			fake.runs.clear();
			tracing = startTracing(undefined, { client: fake as unknown as Client });
			const run = await record({ input: sample() });
			expect(dump(run)).not.toContain(FUND);
			expect(run.inputs.input.fund).toMatch(/^«str:/);
		}
		const production = stderr.mock.calls.filter(([message]) => /production/i.test(String(message)));
		expect(production).toHaveLength(1);
	});

	it("treats an unknown value as masked and warns once", async () => {
		process.env.AUTODOC_TRACE_CONTENT = "verbose-please";
		await record({ input: sample() });
		fake.runs.clear();
		tracing = startTracing(undefined, { client: fake as unknown as Client });
		const run = await record({ input: sample() });
		expect(dump(run)).not.toContain(FUND);
		expect(run.inputs.input.fund).toMatch(/^«str:/);
		const unknown = stderr.mock.calls.filter(([message]) => String(message).includes("verbose-please"));
		expect(unknown).toHaveLength(1);
	});

	it("leaves usage_metadata and metadata unmasked in every mode", async () => {
		for (const value of ["off", "masked", "full"]) {
			process.env.AUTODOC_TRACE_CONTENT = value;
			fake.runs.clear();
			tracing = startTracing(undefined, { client: fake as unknown as Client });
			const run = await record({ input: sample() });
			expect(run.outputs?.usage_metadata).toMatchObject({ input_tokens: 1234, output_tokens: 567, total_tokens: 1801 });
			expect(run.extra?.metadata?.["doc.kind"]).toBe("fund");
			expect(run.extra?.metadata?.["autodoc.usd_cost"]).toBe(0.0421);
		}
	});
});
