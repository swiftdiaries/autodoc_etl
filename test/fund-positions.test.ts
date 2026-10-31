import { readFile } from "node:fs/promises";
import { Check } from "typebox/value";
import { describe, expect, it } from "vitest";
import { type FundPositionsResult, TargetSchemas } from "../src/domain.ts";
import { parseCell } from "../src/ops/money.ts";
import { checkFundPositions, checkResult } from "../src/ops/validate.ts";

const load = async (name: string): Promise<FundPositionsResult> =>
	(JSON.parse(await readFile(new URL(`../evals/synth/gt/${name}.json`, import.meta.url), "utf8")) as { fund_positions: FundPositionsResult }).fund_positions;

const high = (issues: { severity: string; type: string }[]) => issues.filter((i) => i.severity === "high").map((i) => i.type);

describe("fund_positions validation", () => {
	it("accepts the ground truth of a summary schedule and a performance schedule", async () => {
		for (const name of ["lp-01-text-summary-zebra", "lp-02-text-packet-grouped", "lp-04-text-performance"]) {
			const truth = await load(name);
			expect(Check(TargetSchemas.fund_positions, truth), name).toBe(true);
			const issues = checkResult("fund_positions", truth, undefined);
			expect(high(issues), name).toEqual([]);
			expect(issues.map((i) => i.type), name).toEqual(["row_count"]);
		}
	});

	it("rejects a truncated result on the printed total and the page coverage", async () => {
		const truth = await load("lp-01-text-summary-zebra");
		const truncated = { ...truth, positions: truth.positions.filter((p) => p.source.page === 1) };
		const types = high(checkFundPositions(truncated, undefined));
		expect(types).toContain("sum_mismatch");
		expect(types).toContain("page_without_rows");
		const performance = await load("lp-04-text-performance");
		expect(high(checkFundPositions({ ...performance, positions: performance.positions.slice(0, 10) }, undefined))).toContain("sum_mismatch");
		expect(high(checkFundPositions({ positions: [], totals: { schedulePages: [] } }, undefined))).toEqual(["empty", "missing"]);
	});

	it("flags a row whose total value is not nav plus distributions as medium", async () => {
		const truth = await load("lp-01-text-summary-zebra");
		const positions = truth.positions.map((p, i) => (i === 0 ? { ...p, total_value: { value: p.total_value!.value! + 1_000_000, raw: "x" } } : p));
		const issues = checkFundPositions({ ...truth, positions }, undefined);
		expect(issues).toContainEqual(expect.objectContaining({ severity: "medium", type: "total_value_mismatch", field: "positions[0]" }));
		expect(high(issues)).toEqual([]);
	});

	it("does not let nulls dodge the sums", async () => {
		const truth = await load("lp-01-text-summary-zebra");
		const positions = truth.positions.map((p, i) => (i % 3 === 0 ? { ...p, nav: { value: null, raw: "NM" } } : p));
		expect(high(checkFundPositions({ ...truth, positions }, undefined))).toContain("null_cells");
	});

	it("rejects a schema violation", async () => {
		const truth = await load("lp-01-text-summary-zebra");
		const broken = { ...truth, positions: [{ ...truth.positions[0], vintage: "2020", nav: { value: "5", raw: "5" } }] };
		const issues = checkResult("fund_positions", broken, undefined);
		expect(issues.length).toBeGreaterThan(0);
		expect(issues.every((i) => i.severity === "high" && i.type === "schema")).toBe(true);
	});
});

describe("parseCell", () => {
	it("reads declined values as null and a money dash as zero", () => {
		expect(parseCell("NM", "percent")).toEqual({ value: null, raw: "NM" });
		expect(parseCell("N/A", "money", 1000)).toEqual({ value: null, raw: "N/A" });
		expect(parseCell("NM", "multiple")).toEqual({ value: null, raw: "NM" });
		expect(parseCell("-", "money")).toEqual({ value: 0, raw: "-" });
		expect(parseCell("—", "money", 1000)).toEqual({ value: 0, raw: "—" });
	});

	it("parses percent points, multiples and unit-scaled money", () => {
		expect(parseCell("13.3%", "percent")).toEqual({ value: 13.3, raw: "13.3%" });
		expect(parseCell("-0.5%", "percent")).toEqual({ value: -0.5, raw: "-0.5%" });
		expect(parseCell("-11.4", "percent")).toEqual({ value: -11.4, raw: "-11.4" });
		expect(parseCell("1.45x", "multiple")).toEqual({ value: 1.45, raw: "1.45x" });
		expect(parseCell("(1,234)", "money", 1000)).toEqual({ value: -1_234_000, raw: "(1,234)" });
		expect(parseCell("12,050", "money", 1000)).toEqual({ value: 12_050_000, raw: "12,050" });
		expect(parseCell("abc", "money")).toBeUndefined();
	});
});
