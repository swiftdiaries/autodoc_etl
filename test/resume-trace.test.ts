import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fauxAssistantMessage, fauxText } from "@earendil-works/pi-ai";
import { MemoryStorage } from "@earendil-works/pi-durable";
import type { Client } from "langsmith";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { startTracing, type Tracing } from "../src/telemetry-setup.ts";
import { context, DONE, openTestAutodoc, script, SYNTH_01 } from "./support.ts";

interface Run {
	id: string;
	name: string;
	trace_id: string;
	parent_run_id?: string;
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

/** Storage that outlives a Harness, so a second open finds the first one's pending work. */
class SurvivingStorage extends MemoryStorage {
	override async close(): Promise<void> {}
}

let fake: FakeClient;
let tracing: Tracing | undefined;
const saved = { ...process.env };
beforeEach(() => {
	fake = new FakeClient();
	process.env.LANGSMITH_API_KEY = "lsv2_pt_x";
	tracing = startTracing(undefined, { client: fake as unknown as Client });
});
afterEach(async () => {
	await tracing?.shutdown();
	process.env = { ...saved };
});

describe("a conversation resumed on open", () => {
	it("traces the model call that was pending at open under the resumed job", async () => {
		const storage = new SurvivingStorage();
		const workRoot = await mkdtemp(join(process.env.TMPDIR ?? tmpdir(), "autodoc-resume-"));
		const request = { pdfPath: SYNTH_01, target: "holdings" as const, requestId: "resume-1" };

		// First process: the script runs, then the next model call never answers and the process closes with it pending.
		const first = await openTestAutodoc({ storage, workRoot });
		let hung!: () => void;
		const reached = new Promise<void>((resolve) => (hung = resolve));
		first.faux.setResponses([
			script(`text("hi");`),
			(_request, options) => {
				hung();
				// Closing the first process aborts the call; the task stays pending in storage.
				return new Promise((_resolve, reject) => options?.signal?.addEventListener("abort", () => reject(new Error("closed"))));
			},
		]);
		await first.app.submit(request, context);
		await reached;
		await first.app.close(context);

		// Second process: the pending generation resumes on open and must land in the resumed job's trace.
		const second = await openTestAutodoc({ storage, workRoot }, [DONE]);
		const job = await second.app.submit(request, context);
		await job.wait(context).catch(() => undefined);
		await tracing?.shutdown();
		const calls = second.faux.state.callCount;
		await second.app.close(context);

		const runs = [...fake.runs.values()];
		const resumedJob = runs.find((run) => run.name === "job resume-1" && run.extra?.metadata?.["autodoc.resumed"] === true)!;
		expect(resumedJob).toBeDefined();
		const inResumed = runs.filter((run) => run.trace_id === resumedJob.trace_id);
		// Every model call the second process made, including the one that ran as the Harness opened, has a span.
		expect(inResumed.filter((run) => run.name === "agent model call")).toHaveLength(calls);
		expect(runs.filter((run) => run.name === "job resume-1").length).toBe(2);
		await rm(workRoot, { recursive: true, force: true });
	}, 60_000);
});
void fauxAssistantMessage;
void fauxText;
