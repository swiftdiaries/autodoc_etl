import { Type, type Static } from "@earendil-works/pi-ai";
import type { JsonValue } from "@earendil-works/chord";
import { defineDoc } from "@earendil-works/pi-durable";
import type { SandboxSpec } from "./sandbox/provider.ts";

export type Target = "holdings" | "fund_attrs";

/** Per-conversation job record. Written in the creating commit, read by the env function on every tool call. */
export const Job = defineDoc<{ pdfPath?: string; target?: Target; sandbox?: SandboxSpec; result?: JsonValue }>({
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
export const TargetSchemas = { holdings: HoldingsResult, fund_attrs: Type.Record(Type.String(), Type.Unknown()) };

/** A script that passed validation, kept for few-shot retrieval on later documents. */
export interface StoredPipeline {
	script: string;
	target: Target;
	profile: DocProfile;
}

/**
 * How alike two documents' layouts are, 0..1. The top-k stored pipelines by this score are shown to the agent as
 * examples it adapts, so a near miss still helps and an exact match is not required.
 */
export function layoutSimilarity(a: DocProfile, b: DocProfile): number {
	// TODO(you): which features of a financial PDF predict that one extraction script will work on the other?
	throw new Error("not implemented");
}
