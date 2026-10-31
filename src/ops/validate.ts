import type { JsonValue } from "@earendil-works/chord";
import type { Context } from "@earendil-works/chord/context";
import { Type } from "@earendil-works/pi-ai";
import { defineTool, type ToolExecutionApi, type ToolTaskInput } from "@earendil-works/pi-durable";
import { Check, Errors } from "typebox/value";
import { DEFAULT_SCOPE, type DocProfile, type FundPositionsResult, type Holding, type HoldingsResult, Job, MAX_STORED_PIPELINES, Pipelines, type Target, TargetSchemas } from "../domain.ts";
import { sanitizeScript } from "../library.ts";
import { Workspace } from "./workspace.ts";

const Issue = Type.Object({
	severity: Type.Union([Type.Literal("high"), Type.Literal("medium")]),
	type: Type.String(),
	field: Type.String(),
	message: Type.String(),
});
export type Issue = { severity: "high" | "medium"; type: string; field: string; message: string };

const TargetName = Type.Union(Object.keys(TargetSchemas).map((name) => Type.Literal(name)));

/** Printed amounts are rounded to the unit, so sums disagree by a little; a missing row disagrees by a lot more. */
const SUM_TOLERANCE = 0.001;
/** Emitted rows over candidate rows (numeric rows of the SOI tables, which include subtotal and total rows). */
const ROW_RATIO = { high: [0.7, 1.3], medium: [0.9, 1.15] } as const;
/** Fair value of investments over partners' capital; outside this band the schedule and the balance sheet disagree. */
const CAPITAL_RATIO = [0.3, 1.5] as const;

const schemaIssues = (target: Target, result: unknown): Issue[] => {
	const schema = TargetSchemas[target];
	if (Check(schema, result)) return [];
	return [...Errors(schema, result)].slice(0, 5).map((error) => ({ severity: "high", type: "schema", field: error.instancePath || "/", message: error.message }));
};

type Valued = { value: number | null } | undefined;

/** A null cell counts as 0, so the nulls in a column are checked on their own (`null_cells`). */
const sum = <K extends string>(rows: readonly { [P in K]?: Valued }[], field: K): number => rows.reduce((total, row) => total + (row[field]?.value ?? 0), 0);

function sumIssue<K extends string>(rows: readonly { [P in K]?: Valued }[], field: K, printed: number | null | undefined, severity: Issue["severity"]): Issue[] {
	if (printed === undefined || printed === null) return [];
	const emitted = sum(rows, field);
	const tolerance = Math.max(1, Math.abs(printed) * SUM_TOLERANCE);
	if (Math.abs(emitted - printed) <= tolerance) return [];
	return [{ severity, type: "sum_mismatch", field, message: `emitted ${field} sums to ${emitted}, the schedule prints ${printed} (${rows.length} rows)` }];
}

/** How a schedule's pages and tables are named in messages and issue fields. */
interface PageLabels {
	rows: string;
	pages: string;
	pageName: string;
	tables: string;
	outsideType: string;
}

/** Every named page must contribute a row, and rows must not come from pages the result does not name. */
function pageIssues(rowPages: readonly number[], namedPages: readonly number[], labels: PageLabels): Issue[] {
	const issues: Issue[] = [];
	const pagesWithRows = new Set(rowPages);
	for (const page of namedPages) {
		if (!pagesWithRows.has(page)) issues.push({ severity: "high", type: "page_without_rows", field: labels.pages, message: `${labels.pageName} page ${page} contributed no rows` });
	}
	const named = new Set(namedPages);
	const strays = rowPages.filter((page) => !named.has(page)).length;
	if (strays > 0) issues.push({ severity: "medium", type: labels.outsideType, field: labels.rows, message: `${strays} rows cite pages outside ${labels.pages}` });
	return issues;
}

/** Emitted rows against the numeric rows `inspect_pdf` found in the schedule's tables. */
function rowCountIssues(emitted: number, namedPages: readonly number[], profile: DocProfile | undefined, labels: PageLabels): Issue[] {
	const named = new Set(namedPages);
	const candidates = profile?.pages.filter((page) => named.has(page.n)).flatMap((page) => page.tables).reduce((total, table) => total + table.rows, 0);
	if (candidates === undefined) return [{ severity: "medium", type: "row_count", field: labels.rows, message: "no inspect_pdf profile to compare the row count against" }];
	if (candidates === 0 || emitted === 0) return [];
	const ratio = emitted / candidates;
	const severity = ratio < ROW_RATIO.high[0] || ratio > ROW_RATIO.high[1] ? "high" : ratio < ROW_RATIO.medium[0] || ratio > ROW_RATIO.medium[1] ? "medium" : undefined;
	if (severity === undefined) return [];
	return [{ severity, type: "row_count", field: labels.rows, message: `${emitted} rows emitted against ${candidates} candidate rows in the ${labels.tables}` }];
}

const SOI_LABELS: PageLabels = { rows: "holdings", pages: "totals.soiPages", pageName: "SOI", tables: "SOI tables", outsideType: "page_outside_soi" };
const SCHEDULE_LABELS: PageLabels = { rows: "positions", pages: "totals.schedulePages", pageName: "schedule", tables: "schedule tables", outsideType: "page_outside_schedule" };

/**
 * Completeness, not only consistency. Within-row checks pass on an empty or truncated result; these reconcile the
 * rows against facts the rows cannot fake: the printed grand totals, the SOI pages, the candidate row count from
 * `inspect_pdf`, and partners' capital.
 */
export function checkHoldings(result: HoldingsResult, profile: DocProfile | undefined): Issue[] {
	const issues: Issue[] = [];
	const { holdings, totals } = result;
	if (holdings.length === 0) issues.push({ severity: "high", type: "empty", field: "holdings", message: "no holdings emitted" });
	if (totals.soiPages.length === 0) issues.push({ severity: "high", type: "missing", field: "totals.soiPages", message: "no SOI pages named" });
	if (totals.totalFairValue === undefined) issues.push({ severity: "high", type: "missing", field: "totals.totalFairValue", message: "the schedule's grand total fair value was not recovered" });
	if (totals.totalCost === undefined) issues.push({ severity: "medium", type: "missing", field: "totals.totalCost", message: "the schedule's grand total cost was not recovered" });
	if (totals.totalPartnersCapital === undefined) issues.push({ severity: "medium", type: "missing", field: "totals.totalPartnersCapital", message: "total partners' capital was not recovered from the statement of assets and liabilities" });

	holdings.forEach((row, index) => {
		const { fair_value: fv, total_cost: cost, unrealized_gain_loss: ugl } = row;
		if (fv === undefined || cost === undefined || ugl === undefined) return;
		const tolerance = Math.max(2, Math.abs(fv.value) * 0.005);
		if (Math.abs(fv.value - cost.value - ugl.value) > tolerance) {
			issues.push({ severity: "medium", type: "ugl_mismatch", field: `holdings[${index}]`, message: `${row.company_name}: fair value ${fv.value} - cost ${cost.value} != unrealized ${ugl.value}` });
		}
	});

	issues.push(...sumIssue(holdings, "fair_value", totals.totalFairValue?.value, "high"));
	issues.push(...sumIssue(holdings, "total_cost", totals.totalCost?.value, "medium"));

	issues.push(...pageIssues(holdings.map((row) => row.source.page), totals.soiPages, SOI_LABELS));
	issues.push(...rowCountIssues(holdings.length, totals.soiPages, profile, SOI_LABELS));

	if (totals.totalFairValue !== undefined && totals.totalPartnersCapital !== undefined && totals.totalPartnersCapital.value !== 0) {
		const ratio = totals.totalFairValue.value / totals.totalPartnersCapital.value;
		if (ratio < CAPITAL_RATIO[0] || ratio > CAPITAL_RATIO[1]) {
			issues.push({ severity: "medium", type: "capital_reconciliation", field: "totals", message: `investments at fair value are ${(ratio * 100).toFixed(0)}% of partners' capital` });
		}
	}
	return issues;
}

const MONEY_COLUMNS = ["commitment", "contributed", "distributions", "nav", "total_value"] as const;
/** More nulls than this share of a money column and the column's sum check proves nothing. */
const NULL_SHARE = 0.1;

/**
 * Same reconciliation as `checkHoldings` for a fund schedule: printed grand totals, schedule pages, candidate rows.
 * The sum that blocks is nav, or commitment when the schedule has no nav column (a performance table).
 */
export function checkFundPositions(result: FundPositionsResult, profile: DocProfile | undefined): Issue[] {
	const issues: Issue[] = [];
	const { positions, totals } = result;
	if (positions.length === 0) issues.push({ severity: "high", type: "empty", field: "positions", message: "no fund positions emitted" });
	if (totals.schedulePages.length === 0) issues.push({ severity: "high", type: "missing", field: "totals.schedulePages", message: "no schedule pages named" });

	const blocking = totals.nav?.value != null ? "nav" : "commitment";
	if (totals[blocking]?.value == null) issues.push({ severity: "medium", type: "missing", field: `totals.${blocking}`, message: `the schedule's printed ${blocking} total was not recovered` });
	for (const column of MONEY_COLUMNS) {
		issues.push(...sumIssue(positions, column, totals[column]?.value, column === blocking ? "high" : "medium"));
		const nulls = positions.filter((row) => row[column]?.value === null).length;
		if (nulls > positions.length * NULL_SHARE) {
			issues.push({ severity: "high", type: "null_cells", field: column, message: `${nulls} of ${positions.length} rows have no ${column} value, so its sum cannot be checked` });
		}
	}

	positions.forEach((row, index) => {
		const { total_value: tv, nav, distributions } = row;
		if (tv?.value == null || nav?.value == null || distributions?.value == null) return;
		const tolerance = Math.max(2, Math.abs(tv.value) * 0.005);
		if (Math.abs(tv.value - nav.value - distributions.value) > tolerance) {
			issues.push({ severity: "medium", type: "total_value_mismatch", field: `positions[${index}]`, message: `${row.fund_name}: nav ${nav.value} + distributions ${distributions.value} != total value ${tv.value}` });
		}
	});

	issues.push(...pageIssues(positions.map((row) => row.source.page), totals.schedulePages, SCHEDULE_LABELS));
	issues.push(...rowCountIssues(positions.length, totals.schedulePages, profile, SCHEDULE_LABELS));
	return issues;
}

/** Per target: what to run once the result matches its schema. A target without a check passes on schema alone. */
const CHECKS = {
	holdings: (result, profile) => checkHoldings(result as HoldingsResult, profile),
	fund_attrs: () => [],
	fund_positions: (result, profile) => checkFundPositions(result as FundPositionsResult, profile),
} satisfies Record<Target, (result: unknown, profile: DocProfile | undefined) => Issue[]>;

export function checkResult(target: Target, result: unknown, profile: DocProfile | undefined): Issue[] {
	const schema = schemaIssues(target, result);
	return schema.length > 0 ? schema : CHECKS[target](result, profile);
}

/** Printed currency names become ISO codes at the boundary, so "RMB" and "CNY" rows compare equal downstream. */
const CURRENCY_ALIASES: Record<string, string> = { rmb: "CNY", renminbi: "CNY", yuan: "CNY", "us$": "USD", "u.s. dollars": "USD", euro: "EUR", euros: "EUR" };

export function normalizeResult(target: Target, result: unknown): unknown {
	if (target !== "holdings" || result === null || typeof result !== "object") return result;
	const { holdings, ...rest } = result as { holdings?: unknown };
	if (!Array.isArray(holdings)) return result;
	return {
		...rest,
		holdings: holdings.map((row: unknown) => {
			if (row === null || typeof row !== "object" || typeof (row as Holding).currency !== "string") return row;
			const currency = (row as Holding).currency!.trim();
			return { ...row, currency: CURRENCY_ALIASES[currency.toLowerCase()] ?? currency.toUpperCase() };
		}),
	};
}

async function workspaceOf(api: ToolExecutionApi, context: Context): Promise<{ workspace: Workspace; target: Target; scope: string }> {
	const job = await api.snapshot(Job, api.conversationId, context);
	if (job?.sandbox === undefined || job.target === undefined) throw new Error("no job on this conversation");
	return { workspace: new Workspace(job.sandbox.hostDir), target: job.target, scope: job.scope ?? DEFAULT_SCOPE };
}

/** The codemode script this nested call runs in: walk up to the model-issued call and read its `code` argument. */
export async function scriptOf(api: ToolExecutionApi, context: Context): Promise<string | undefined> {
	let task = await api.getTask(api.taskId, context);
	for (let depth = 0; task !== undefined && depth < 8; depth++) {
		const input = task.input as ToolTaskInput;
		if (input.kind === "model") {
			const entry = await api.commit((tx) => tx.entry(input.assistant), context);
			for (const message of entry?.model ?? []) {
				if (message.role !== "assistant") continue;
				const call = message.content.find((block) => block.type === "toolCall" && block.id === input.callId);
				if (call?.type === "toolCall" && typeof call.arguments.code === "string") return call.arguments.code;
			}
			return undefined;
		}
		task = await api.getTask(input.parent, context);
	}
	return undefined;
}

export const validate = defineTool({
	name: "validate",
	description: "Check a result for consistency and completeness against the document. Returns issues; empty means valid, `high` ones block emit_result.",
	parameters: Type.Object({ target: TargetName, result: Type.Unknown() }),
	structuredOutputSchema: Type.Array(Issue),
	replay: "safe",
	callers: ["tools"],
	execute: async (args, api, context) => {
		const { workspace } = await workspaceOf(api, context);
		const issues = checkResult(args.target as Target, normalizeResult(args.target as Target, args.result), await workspace.profile());
		return { output: [{ type: "text", text: issues.length === 0 ? "valid" : issues.map((i) => `${i.severity} ${i.type} ${i.field}: ${i.message}`).join("\n") }], structuredOutput: issues };
	},
});

/**
 * Runs `validate` and refuses on high-severity issues; otherwise commits the result to the Job doc and the script to
 * the pipeline library. A nested call's `control` never reaches the generation, so harness.ts ends the run after a
 * script that commits a result without issues, and its wait loop sends the model back while no result is committed.
 */
export const emitResult = defineTool({
	name: "emit_result",
	description: "Submit the final result. Rejected with the issues if validation finds high-severity ones; accepted results are committed.",
	parameters: Type.Object({ target: TargetName, result: Type.Unknown() }),
	structuredOutputSchema: Type.Object({ accepted: Type.Boolean(), issues: Type.Array(Issue) }),
	callers: ["tools"],
	execute: async (args, api, context) => {
		const { workspace, target, scope } = await workspaceOf(api, context);
		if (args.target !== target) {
			return { output: [{ type: "text", text: `this job's target is ${target}` }], structuredOutput: { accepted: false, issues: [{ severity: "high", type: "target", field: "target", message: `this job extracts ${target}` }] } };
		}
		const result = normalizeResult(target, args.result) as JsonValue;
		const profile = await workspace.profile();
		const issues = checkResult(target, result, profile);
		const accepted = issues.every((issue) => issue.severity !== "high");
		if (accepted) {
			const script = await scriptOf(api, context);
			const stored = script === undefined ? undefined : sanitizeScript(script);
			await api.commit(async (tx) => {
				Object.assign(await tx.doc(Job, api.conversationId), { result, resultIssues: issues.length });
				if (stored !== undefined && profile !== undefined) {
					const library = await tx.doc(Pipelines);
					library.pipelines.push({ script: stored, target, scope, profile });
					if (library.pipelines.length > MAX_STORED_PIPELINES) library.pipelines.splice(0, library.pipelines.length - MAX_STORED_PIPELINES);
				}
			}, context);
		}
		const text = accepted ? `accepted${issues.length > 0 ? ` with ${issues.length} medium issues` : ""}` : `rejected:\n${issues.map((i) => `${i.severity} ${i.type} ${i.field}: ${i.message}`).join("\n")}`;
		return { output: [{ type: "text", text }], structuredOutput: { accepted, issues } };
	},
});

export const checkOps = [validate, emitResult];
