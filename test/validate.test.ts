import { copyFile, mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import type { DocProfile, HoldingsResult } from "../src/domain.ts";
import { inspectPdf } from "../src/ops/doc-ops.ts";
import { checkHoldings, checkResult, normalizeResult } from "../src/ops/validate.ts";
import { localProvider } from "../src/sandbox/local.ts";
import { context, SYNTH_01 } from "./support.ts";

const GT = new URL("../evals/synth/gt/synth-01-boxed-fof-asset_class.json", import.meta.url);

let truth: HoldingsResult;
let profile: DocProfile;
let hostDir: string;

beforeAll(async () => {
	truth = (JSON.parse(await readFile(GT, "utf8")) as { holdings: HoldingsResult }).holdings;
	hostDir = await mkdtemp(join(process.env.TMPDIR ?? tmpdir(), "autodoc-validate-"));
	await copyFile(SYNTH_01, join(hostDir, "input.pdf"));
	profile = await inspectPdf(await localProvider.open({ provider: "local", hostDir, allowedHosts: [] }, context), context);
}, 120_000);

afterAll(async () => {
	await rm(hostDir, { recursive: true, force: true });
});

const high = (issues: { severity: string; type: string }[]) => issues.filter((i) => i.severity === "high").map((i) => i.type);

describe("validate reconciles rows against the document", () => {
	it("accepts the ground truth for synth-01", () => {
		expect(checkHoldings(truth, profile)).toEqual([]);
	});

	it("rejects a truncated result on the printed total, the page coverage and the row count", () => {
		const truncated = { ...truth, holdings: truth.holdings.slice(0, 100) };
		const types = high(checkHoldings(truncated, profile));
		expect(types).toContain("sum_mismatch");
		expect(types).toContain("page_without_rows");
		expect(types).toContain("row_count");
	});

	it("rejects an empty result and a result without SOI pages or a grand total", () => {
		expect(high(checkHoldings({ holdings: [], totals: { soiPages: [] } }, profile))).toEqual(expect.arrayContaining(["empty", "missing"]));
		const noTotal = { ...truth, totals: { ...truth.totals, totalFairValue: undefined } };
		expect(high(checkHoldings(noTotal, profile))).toEqual(["missing"]);
	});

	it("catches one wrong number through the sum even when every row is present", () => {
		const first = truth.holdings[0]!;
		const wrong = { ...truth, holdings: [{ ...first, fair_value: { value: first.fair_value!.value * 10, raw: first.fair_value!.raw } }, ...truth.holdings.slice(1)] };
		expect(high(checkHoldings(wrong, profile))).toEqual(["sum_mismatch"]);
	});

	it("flags a row whose unrealized gain disagrees with fair value minus cost as medium", () => {
		const first = truth.holdings[0]!;
		const rows = [{ ...first, unrealized_gain_loss: { value: 1, raw: "0.0" } }, ...truth.holdings.slice(1)];
		const issues = checkHoldings({ ...truth, holdings: rows }, profile);
		expect(issues.map((i) => [i.severity, i.type])).toEqual([["medium", "ugl_mismatch"]]);
	});

	it("reports schema violations before anything else", () => {
		const types = checkResult("holdings", { holdings: [{ company_name: 1 }], totals: {} }, profile);
		expect(types.every((i) => i.severity === "high" && i.type === "schema")).toBe(true);
		expect(types.length).toBeGreaterThan(0);
	});

	it("normalizes printed currency names to ISO codes", () => {
		const row = { ...truth.holdings[0]!, currency: "RMB" };
		const out = normalizeResult("holdings", { ...truth, holdings: [row, { ...row, currency: "usd" }, truth.holdings[1]] }) as HoldingsResult;
		expect(out.holdings.map((h) => h.currency)).toEqual(["CNY", "USD", undefined]);
	});
});
