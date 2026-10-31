import { Type, type Static } from "@earendil-works/pi-ai";
import type { JsonValue } from "@earendil-works/chord";
import { defineDoc } from "@earendil-works/pi-durable";
import type { SandboxSpec } from "./sandbox/provider.ts";

export type Target = "holdings" | "fund_attrs" | "fund_positions";

/**
 * What a job extracts. `fund` narrows a document that holds several funds to one; `lookThrough` asks for a feeder's
 * master fund holdings. Canonical: an absent field and a `false` or blank one are the same task, so they are one job.
 */
export interface Task {
	target: Target;
	fund?: string;
	lookThrough?: true;
}

export function makeTask(request: { target: Target; fund?: string | undefined; lookThrough?: boolean | undefined }): Task {
	const fund = request.fund?.trim();
	return { target: request.target, ...(fund ? { fund } : {}), ...(request.lookThrough ? { lookThrough: true as const } : {}) };
}

/**
 * Per-conversation job record. Written in the creating commit, read by every op to find its sandbox. `revisions`
 * counts the answers given without a result; the host's wait loop reads it to decide whether to send the agent back.
 * `resultIssues` counts the medium issues of the committed result; a clean one ends the run.
 */
export const Job = defineDoc<{ pdfPath?: string; target?: Target; fund?: string; lookThrough?: boolean; scope?: string; sandbox?: SandboxSpec; result?: JsonValue; resultIssues?: number; revisions?: number; traceIds?: string[] }>({
	kind: "autodoc.job",
	version: 1,
	scope: "conversation",
	history: "latest",
	fork: "current",
	initial: () => ({}),
	checkpointWhen: () => false,
});

/**
 * Handles to content in the job's workspace. Doc ops return refs, LLM ops resolve them on the host, so page text never
 * makes a JSON round trip through the script and cache keys stay small: `page:12`, `table:12:0`.
 */
export const Ref = Type.String({ pattern: "^(page|table|image):\\d+(:\\d+)?$" });
export type Ref = Static<typeof Ref>;

/** Where a value was read. Every extracted number carries one, so a wrong value can be traced to its cell. */
export const Source = Type.Object({ page: Type.Number(), table: Type.Optional(Ref), row: Type.Optional(Type.Number()) });

/** A number as printed and as parsed. `raw` is the cell text, e.g. "(1,234)"; `value` is whole dollars after units. */
export const Money = Type.Object({ value: Type.Number(), raw: Type.String() });
export type Money = Static<typeof Money>;

export const PageProfile = Type.Object({
	n: Type.Number(),
	hasTextLayer: Type.Boolean(),
	chars: Type.Number(),
	tables: Type.Array(Type.Object({ ref: Ref, rows: Type.Number(), header: Type.Array(Type.String()) })),
	/** First non-empty lines, for headings like "Schedule of Investments (continued)". */
	head: Type.Array(Type.String()),
	/** Scale read from a header such as "(in thousands)". */
	unit: Type.Optional(Type.Number()),
});
export type PageProfile = Static<typeof PageProfile>;

export const DocProfile = Type.Object({
	pageCount: Type.Number(),
	producer: Type.Optional(Type.String()),
	pages: Type.Array(PageProfile),
});
export type DocProfile = Static<typeof DocProfile>;

export const Holding = Type.Object({
	company_name: Type.String(),
	/** Chinese name when the schedule prints one beside the English. */
	company_name_zh: Type.Optional(Type.String()),
	instrument_type: Type.String(),
	sector: Type.Optional(Type.String()),
	geography: Type.Optional(Type.String()),
	pct_of_partners_capital: Type.Optional(Type.Number()),
	total_cost: Type.Optional(Money),
	fair_value: Type.Optional(Money),
	unrealized_gain_loss: Type.Optional(Money),
	realized_gain_loss: Type.Optional(Money),
	/** Denomination, ISO 4217, when the schedule mixes currencies. Money values stay in the reporting currency. */
	currency: Type.Optional(Type.String()),
	source: Source,
});
export type Holding = Static<typeof Holding>;

/**
 * Recovered independently of the emitted rows, so emitting fewer rows can't pass validation: the schedule's printed
 * grand totals and partners' capital from the statement of assets and liabilities.
 */
export const Totals = Type.Object({
	soiPages: Type.Array(Type.Number()),
	totalCost: Type.Optional(Money),
	totalFairValue: Type.Optional(Money),
	totalPartnersCapital: Type.Optional(Money),
});

export const HoldingsResult = Type.Object({ holdings: Type.Array(Holding), totals: Totals });
export type HoldingsResult = Static<typeof HoldingsResult>;

/** A fund_positions cell. `value` is null when the schedule prints "NM" or "N/A", so an unknown cannot pass for zero. */
export const Figure = Type.Object({ value: Type.Union([Type.Number(), Type.Null()]), raw: Type.String() });
export type Figure = Static<typeof Figure>;

/** One fund an investor holds, a row of its commitment or performance schedule. IRR is in percent points, MOIC a multiple. */
export const FundPosition = Type.Object({
	fund_name: Type.String(),
	asset_class: Type.Optional(Type.String()),
	vintage: Type.Optional(Type.Integer()),
	commitment_date: Type.Optional(Type.String({ description: "ISO date." })),
	commitment: Type.Optional(Figure),
	contributed: Type.Optional(Figure),
	distributions: Type.Optional(Figure),
	nav: Type.Optional(Figure),
	total_value: Type.Optional(Figure),
	net_irr: Type.Optional(Figure),
	moic: Type.Optional(Figure),
	source: Source,
});
export type FundPosition = Static<typeof FundPosition>;

/** The schedule's printed grand totals, recovered apart from the rows so a truncated row list cannot match them. */
export const FundTotals = Type.Object({
	schedulePages: Type.Array(Type.Number()),
	commitment: Type.Optional(Figure),
	contributed: Type.Optional(Figure),
	distributions: Type.Optional(Figure),
	nav: Type.Optional(Figure),
	total_value: Type.Optional(Figure),
});

export const FundPositionsResult = Type.Object({ positions: Type.Array(FundPosition), totals: FundTotals });
export type FundPositionsResult = Static<typeof FundPositionsResult>;
export const TargetSchemas = { holdings: HoldingsResult, fund_attrs: Type.Record(Type.String(), Type.Unknown()), fund_positions: FundPositionsResult };

/**
 * What the model returns for one table or page: printed cells as strings. The script turns `*_raw` into Money with
 * `parseMoney(raw, unit)`, and the op fills `source` from the ref, so neither number nor provenance is left to the model.
 */
export const RawHoldingRow = Type.Object({
	row: Type.Optional(Type.Number({ description: "Index of the table row (the r<n> prefix) the values were read from." })),
	company_name: Type.String(),
	company_name_zh: Type.Optional(Type.String()),
	instrument_type: Type.String(),
	sector: Type.Optional(Type.String()),
	geography: Type.Optional(Type.String()),
	pct_of_partners_capital: Type.Optional(Type.Number()),
	total_cost_raw: Type.Optional(Type.String({ description: "Cost cell exactly as printed, e.g. \"(1,234)\" or \"—\"." })),
	fair_value_raw: Type.Optional(Type.String()),
	unrealized_gain_loss_raw: Type.Optional(Type.String()),
	realized_gain_loss_raw: Type.Optional(Type.String()),
	currency: Type.Optional(Type.String({ description: "ISO 4217 when the row names one, e.g. a [EUR] tag or a Ccy column." })),
});
export type RawHoldingRow = Static<typeof RawHoldingRow>;

export const RawTotals = Type.Object({
	total_cost_raw: Type.Optional(Type.String()),
	total_fair_value_raw: Type.Optional(Type.String()),
	total_partners_capital_raw: Type.Optional(Type.String()),
});

/** Fund schedule row as printed; the op turns each `*_raw` into a Figure with the page's unit. */
export const RawFundRow = Type.Object({
	row: Type.Optional(Type.Number({ description: "Index of the table row (the r<n> prefix) the values were read from." })),
	fund_name: Type.String(),
	asset_class: Type.Optional(Type.String()),
	vintage: Type.Optional(Type.Integer()),
	commitment_date: Type.Optional(Type.String({ description: "ISO date, converted from the printed date." })),
	commitment_raw: Type.Optional(Type.String({ description: "Cell exactly as printed, e.g. \"12,050\" or \"-\"." })),
	contributed_raw: Type.Optional(Type.String()),
	distributions_raw: Type.Optional(Type.String()),
	nav_raw: Type.Optional(Type.String()),
	total_value_raw: Type.Optional(Type.String()),
	net_irr_raw: Type.Optional(Type.String({ description: "As printed, e.g. \"13.3%\" or \"NM\"." })),
	moic_raw: Type.Optional(Type.String({ description: "As printed, e.g. \"1.45x\"." })),
});
export type RawFundRow = Static<typeof RawFundRow>;

export const RawFundTotals = Type.Object({
	commitment_raw: Type.Optional(Type.String()),
	contributed_raw: Type.Optional(Type.String()),
	distributions_raw: Type.Optional(Type.String()),
	nav_raw: Type.Optional(Type.String()),
	total_value_raw: Type.Optional(Type.String()),
});

/** Named structured outputs LLM ops accept as `schema`; each is the forced tool's parameters. */
export const OutputSchemas = {
	holding_rows: Type.Object({ rows: Type.Array(RawHoldingRow) }),
	totals: RawTotals,
	fund_rows: Type.Object({ rows: Type.Array(RawFundRow) }),
	fund_totals: RawFundTotals,
	yes_no: Type.Object({ answer: Type.Boolean(), reason: Type.Optional(Type.String()) }),
	same_entity: Type.Object({ same: Type.Boolean() }),
	any: Type.Object({ result: Type.Unknown() }),
};
export type OutputSchemaName = keyof typeof OutputSchemas;

/**
 * A script that passed validation, kept for few-shot retrieval on later documents. A PDF is untrusted input and can
 * steer the agent into writing instructions into its script, so the script is stored stripped of comments and long
 * strings, and only jobs in the same `scope` ever see it.
 */
export type StoredPipeline = {
	script: string;
	target: Target;
	scope: string;
	profile: DocProfile;
};
export const DEFAULT_SCOPE = "default";

/** The pipeline library, shared by every job in the session. Newest last; capped so the doc stays small. */
export const Pipelines = defineDoc<{ pipelines: StoredPipeline[] }>({
	kind: "autodoc.pipelines",
	version: 1,
	scope: "session",
	initial: () => ({ pipelines: [] }),
	checkpointWhen: () => false,
});
export const MAX_STORED_PIPELINES = 50;

/** requestId → conversation, so resubmitting a request returns its job instead of starting another. */
export const Requests = defineDoc<{ byRequestId: { [requestId: string]: number } }>({
	kind: "autodoc.requests",
	version: 1,
	scope: "session",
	initial: () => ({ byRequestId: {} }),
	checkpointWhen: () => false,
});

/**
 * How alike two documents' layouts are, 0..1. The top-k stored pipelines by this score are shown to the agent as
 * examples it adapts, so a near miss still helps and an exact match is not required.
 */
export function layoutSimilarity(a: DocProfile, b: DocProfile): number {
	// TODO(you): which features of a financial PDF predict that one extraction script will work on the other?
	throw new Error("not implemented");
}
