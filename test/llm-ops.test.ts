import { readFile } from "node:fs/promises";
import { join } from "node:path";
import type { JsonObject } from "@earendil-works/pi-durable";
import { afterEach, describe, expect, it } from "vitest";
import { jobDirName } from "../src/harness.ts";
import { context, DONE, doneAfter, emitFrom, openTestAutodoc, readRows, script, SYNTH_01, type TestAutodoc } from "./support.ts";

let app: TestAutodoc;
afterEach(async () => {
	await app?.close();
});

const MAP_TWO_TABLES = `
const doc = await tools.inspect_pdf({});
const rows = await tools.llm_map({ items: ["table:4:0", "table:9:0"], prompt: "Extract every holding row.", schema: "holding_rows" });
store("rows", rows.map((r) => r.length));
store("first", rows[0][0]);
text("mapped");`;

describe("llm ops through the real harness", () => {
	it("llm_map resolves refs on the host and fills provenance; a repeat script hits the cache and skips the model", async () => {
		app = await openTestAutodoc({ maxRevisions: 0 });
		app.faux.setResponses([script(MAP_TWO_TABLES), emitFrom(readRows), emitFrom(readRows), script(MAP_TWO_TABLES), DONE]);
		const job = await app.app.submit({ pdfPath: SYNTH_01, target: "holdings", requestId: "cache" }, context);
		await expect(job.wait(context)).rejects.toThrow(/no accepted result/);

		expect(app.faux.getPendingResponseCount()).toBe(0);
		expect(app.faux.state.callCount).toBe(5);

		const trace = (await readFile(join(app.workRoot, jobDirName("default", "cache"), "artifacts", "trace.jsonl"), "utf8")).trim().split("\n").map((line) => JSON.parse(line) as { op: string; item: string; cached: boolean; usage?: { cost: { total: number } } });
		const paid = trace.filter((t) => !t.cached);
		const free = trace.filter((t) => t.cached);
		expect(paid.map((t) => `${t.op} ${t.item}`).sort()).toEqual(["llm_map table:4:0", "llm_map table:9:0"]);
		expect(free.map((t) => `${t.op} ${t.item}`).sort()).toEqual(["llm_map table:4:0", "llm_map table:9:0"]);
		expect(trace.indexOf(free[0]!)).toBeGreaterThan(trace.indexOf(paid[1]!));
		expect(paid.every((t) => typeof t.usage?.cost.total === "number")).toBe(true);
		expect(free.every((t) => t.usage === undefined)).toBe(true);
	}, 120_000);

	it("a failed item stays in place as an error instead of sinking the batch", async () => {
		app = await openTestAutodoc({ maxRevisions: 0 });
		const code = `
await tools.inspect_pdf({});
const out = await tools.llm_map({ items: ["table:4:0", "table:9:0"], prompt: "rows", schema: "holding_rows" });
text(JSON.stringify(out.map((r) => Array.isArray(r) ? r.length : r.error)));`;
		const brokenForPage9 = emitFrom((text) => (text.includes("[table:9:0]") ? { rows: "not a list" } : readRows(text)));
		const seen: { output?: string } = {};
		app.faux.setResponses([script(code), brokenForPage9, brokenForPage9, doneAfter(seen)]);
		const job = await app.app.submit({ pdfPath: SYNTH_01, target: "holdings", requestId: "partial" }, context);
		await expect(job.wait(context)).rejects.toThrow(/no accepted result/);
		expect(app.faux.getPendingResponseCount()).toBe(0);
		const printed = /\[(\d+),"model output does not match schema holding_rows: \/rows: must be array"\]/.exec(seen.output ?? "");
		expect(printed, seen.output).not.toBeNull();
		expect(Number(printed![1])).toBeGreaterThan(0);
	}, 120_000);

	it("drops an optional field the model filled with an unreadable cell and keeps the row", async () => {
		app = await openTestAutodoc({ maxRevisions: 0 });
		const code = `
await tools.inspect_pdf({});
const [rows] = await tools.llm_map({ items: ["table:4:0"], prompt: "rows", schema: "holding_rows" });
text(JSON.stringify(Array.isArray(rows) ? rows.slice(0, 2) : rows));`;
		const dashPercent = emitFrom((text) => ({ rows: (readRows(text).rows as JsonObject[]).map((row) => ({ ...row, pct_of_partners_capital: "—" })) }));
		const seen: { output?: string } = {};
		app.faux.setResponses([script(code), dashPercent, doneAfter(seen)]);
		const job = await app.app.submit({ pdfPath: SYNTH_01, target: "holdings", requestId: "dash" }, context);
		await expect(job.wait(context)).rejects.toThrow(/no accepted result/);
		const printed = /\[\{.*\}\]/s.exec(seen.output ?? "");
		expect(printed, seen.output).not.toBeNull();
		const rows = JSON.parse(printed![0]) as JsonObject[];
		expect(rows).toHaveLength(2);
		expect(rows.every((row) => !("pct_of_partners_capital" in row) && typeof row.company_name === "string" && row.fair_value !== undefined)).toBe(true);
	}, 120_000);
});
