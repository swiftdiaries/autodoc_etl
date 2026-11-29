import { createHash } from "node:crypto";
import type { JsonValue } from "@earendil-works/chord";
import type { Context } from "@earendil-works/chord/context";
import { hasApi, type ImageContent, type TextContent, Type, type Usage } from "@earendil-works/pi-ai";
import { defineDoc, defineTool, type ModelRef, type ToolExecutionApi, type ToolRegistration } from "@earendil-works/pi-durable";
import type { TSchema } from "typebox";
import { Check, Errors } from "typebox/value";
import { OutputSchemas, type OutputSchemaName } from "../domain.ts";
import type { SandboxRegistry } from "../sandbox/provider.ts";
import { jobSandbox } from "./doc-ops.ts";
import { type CellKind, parseCell, parseMoney } from "./money.ts";
import { sizeFields, withSpan } from "../telemetry.ts";
import { parseRef, Workspace } from "./workspace.ts";

/** A ref (resolved to content on the host) or a small JSON value built by the script. */
const Items = Type.Array(Type.Unknown());
const SchemaName = Type.Union(Object.keys(OutputSchemas).map((name) => Type.Literal(name)));
const Common = {
	items: Items,
	prompt: Type.String({ description: "Instructions. The item's content is appended; image refs are sent as images." }),
	model: Type.Optional(Type.String({ description: "Model id; defaults to the job's extraction model." })),
};

/**
 * Host-owned prompts for the extraction schemas. The agent never rewrites them, so a script revision that only changes
 * what it selects or how it cleans the rows hits the cache; column quirks go in `hints`.
 */
export const EXTRACT_PROMPTS = {
	holding_rows:
		"This is one table of a private fund's Schedule of Investments. Return every investment row: company_name (the full name as printed, legal suffixes such as \", L.P.\" or \", Inc.\" included, without footnote markers), instrument_type, sector and geography from the headings above the row when the schedule groups by them, pct_of_partners_capital as a number when printed, and the cost and fair value cells, matched to their column headers, copied exactly as printed into total_cost_raw and fair_value_raw. Skip subtotal, total, and heading rows. Cite the r<n> row index as row.",
	fund_rows:
		"This is one table of an investor's schedule of fund investments (commitments, contributions, distributions, NAV, performance). Return one row per fund: fund_name as printed, asset_class and vintage (a four-digit year) when printed, commitment_date as an ISO date when printed, and every amount, net IRR and multiple cell copied exactly as printed into its *_raw field (\"-\", \"NM\" and \"13.3%\" stay as they are). Leave a field out when the table has no such column. Skip subtotal, total, and group heading rows. Cite the r<n> row index as row.",
	totals:
		"This is the last table of a fund's Schedule of Investments, or its statement of assets and liabilities. Copy the grand total cost into total_cost_raw, the grand total fair value into total_fair_value_raw, and the total partners' capital (or total net assets) into total_partners_capital_raw, each exactly as printed. Leave out a field this item does not print.",
	fund_totals:
		"This is the last table of an investor's schedule of fund investments. Copy the amount cells of its grand total row exactly as printed into commitment_raw, contributed_raw, distributions_raw, nav_raw and total_value_raw. Leave out a field the table has no column for.",
} satisfies Partial<Record<OutputSchemaName, string>>;
export type ExtractSchema = keyof typeof EXTRACT_PROMPTS;

const isExtractSchema = (schema: string): schema is ExtractSchema => schema in EXTRACT_PROMPTS;

/**
 * The prompt an llm_map call sends. An extraction schema takes the host prompt plus sorted, deduped hints (sorted so
 * their order never busts the cache); any other schema takes the caller's prompt and no hints.
 */
export function extractPrompt(schema: OutputSchemaName | undefined, prompt: string | undefined, hints: readonly string[] | undefined): string {
	if (schema !== undefined && isExtractSchema(schema)) {
		if (prompt !== undefined) throw new Error(`llm_map with schema ${schema} uses a fixed prompt; drop \`prompt\` and pass \`hints\` for column notes instead`);
		const notes = [...new Set((hints ?? []).map((hint) => hint.trim()).filter((hint) => hint !== ""))].sort();
		return notes.length === 0 ? EXTRACT_PROMPTS[schema] : `${EXTRACT_PROMPTS[schema]}\n\nColumn notes:\n${notes.map((note) => `- ${note}`).join("\n")}`;
	}
	if (hints !== undefined) throw new Error(`llm_map with schema ${schema ?? "none"} takes no \`hints\`; write \`prompt\``);
	if (prompt === undefined) throw new Error(`llm_map with schema ${schema ?? "none"} needs a \`prompt\``);
	return prompt;
}

export interface LlmOpDeps {
	sandboxes: SandboxRegistry;
	extractModel: ModelRef;
	/** Model requests in flight per op. */
	concurrency?: number;
}

/**
 * Model results that outlive the script that asked for them. Codemode's own nested-call results are deleted when the
 * script settles, so without this every revision the agent writes pays again for the pages it already read.
 * Keyed by hash(model, prompt, schema, item); refs keep the key independent of page text.
 */
export const LlmCache = defineDoc<{ entries: { [key: string]: { output: JsonValue; op: string } } }>({
	kind: "autodoc.llm-cache",
	version: 1,
	scope: "conversation",
	history: "latest",
	fork: "current",
	initial: () => ({ entries: {} }),
	checkpointWhen: () => false,
});

const SYSTEM_PROMPT = [
	"You extract data from one piece of a financial statement. Answer only by calling the `emit` tool.",
	"Copy printed amounts exactly as strings: keep parentheses, dashes, commas, decimals and currency symbols; never scale units.",
	"Rows are prefixed `r<n>`; cite that n as `row` when the schema asks for it.",
].join("\n");
const EMIT = "emit";

export interface ModelCall {
	op: string;
	prompt: string;
	item: unknown;
	schema?: OutputSchemaName;
	model?: string;
}

export type ModelResult = { output: JsonValue; usage?: Usage; cached: boolean };

function hash(value: unknown): string {
	return createHash("sha256").update(JSON.stringify(value)).digest("hex").slice(0, 32);
}

async function itemContent(workspace: Workspace, item: unknown): Promise<TextContent | ImageContent> {
	const ref = parseRef(item);
	if (ref === undefined) return { type: "text", text: typeof item === "string" ? item : JSON.stringify(item) };
	const content = await workspace.content(ref);
	return typeof content === "string" ? { type: "text", text: `[${item as string}]\n${content}` } : content;
}

type UnitOf = (page: number) => number;

const defined = (fields: Record<string, JsonValue | undefined>): Record<string, JsonValue> =>
	Object.fromEntries(Object.entries(fields).filter((entry): entry is [string, JsonValue] => entry[1] !== undefined));

type ParseCell = (raw: string, unit: number) => JsonValue | undefined;
const asMoney: ParseCell = (raw, unit) => parseMoney(raw, unit);
const asCell = (kind: CellKind): ParseCell => (raw, unit) => parseCell(raw, kind, unit);

/** For each schema that carries printed cells: which `*_raw` field becomes which field, and how it is parsed. */
const SCHEMA_CELLS: Partial<Record<OutputSchemaName, readonly (readonly [raw: string, field: string, parse: ParseCell])[]>> = {
	holding_rows: [
		["total_cost_raw", "total_cost", asMoney],
		["fair_value_raw", "fair_value", asMoney],
		["unrealized_gain_loss_raw", "unrealized_gain_loss", asMoney],
		["realized_gain_loss_raw", "realized_gain_loss", asMoney],
	],
	totals: [
		["total_cost_raw", "totalCost", asMoney],
		["total_fair_value_raw", "totalFairValue", asMoney],
		["total_partners_capital_raw", "totalPartnersCapital", asMoney],
	],
	fund_rows: [
		["commitment_raw", "commitment", asCell("money")],
		["contributed_raw", "contributed", asCell("money")],
		["distributions_raw", "distributions", asCell("money")],
		["nav_raw", "nav", asCell("money")],
		["total_value_raw", "total_value", asCell("money")],
		["net_irr_raw", "net_irr", asCell("percent")],
		["moic_raw", "moic", asCell("multiple")],
	],
	fund_totals: [
		["commitment_raw", "commitment", asCell("money")],
		["contributed_raw", "contributed", asCell("money")],
		["distributions_raw", "distributions", asCell("money")],
		["nav_raw", "nav", asCell("money")],
		["total_value_raw", "total_value", asCell("money")],
	],
};

/**
 * A raw record with its printed cells parsed at the page's unit. Each parsed field carries its `raw`, so the `*_raw`
 * copy goes; a cell that does not parse keeps only its `*_raw`, for the script to see.
 */
function withParsedCells(schema: OutputSchemaName, record: Record<string, JsonValue>, unit: number): Record<string, JsonValue> {
	const out = { ...record };
	for (const [rawField, field, parse] of SCHEMA_CELLS[schema] ?? []) {
		const raw = record[rawField];
		const parsed = typeof raw === "string" ? parse(raw, unit) : undefined;
		if (parsed === undefined || parsed === null) continue;
		out[field] = parsed;
		delete out[rawField];
	}
	return out;
}

type SchemaNode = { properties?: Record<string, SchemaNode>; items?: SchemaNode; required?: readonly string[] };

/**
 * The model's answer without the optional fields whose value breaks the schema, such as "—" where a percentage goes:
 * one unreadable cell drops that field of that row instead of failing every row of the item.
 */
function withoutBadOptionals(schema: TSchema, raw: unknown): unknown {
	const copy = structuredClone(raw);
	// Errors yields a bounded batch, so prune until a pass removes nothing.
	for (let dropped = true; dropped; ) {
		dropped = false;
		for (const error of Errors(schema, copy)) {
			const path = error.instancePath.split("/").slice(1);
			const field = path.pop();
			if (field === undefined) continue;
			let node = schema as SchemaNode | undefined;
			let parent: unknown = copy;
			for (const key of path) {
				node = Array.isArray(parent) ? node?.items : node?.properties?.[key];
				parent = (parent as Record<string, unknown> | undefined)?.[key];
			}
			const optional = node?.properties?.[field] !== undefined && !(node.required ?? []).includes(field);
			if (optional && parent !== null && typeof parent === "object" && field in parent) {
				delete (parent as Record<string, unknown>)[field];
				dropped = true;
			}
		}
	}
	return copy;
}

/**
 * Provenance and numbers are the op's to fill, never the model's: the ref says which page and table, the model only
 * says which row, and the printed cells become Money (or Figures) here with the page's unit from `inspect_pdf`.
 */
function finish(schema: OutputSchemaName, output: JsonValue, item: unknown, unitOf: UnitOf): JsonValue {
	const ref = parseRef(item);
	const page = ref?.page ?? 0;
	const unit = unitOf(page);
	switch (schema) {
		case "any":
			return (output as { result: JsonValue }).result ?? null;
		case "holding_rows":
		case "fund_rows":
			return (output as { rows: ({ row?: number } & Record<string, JsonValue>)[] }).rows.map(({ row, ...rest }) => ({
				...withParsedCells(schema, rest, unit),
				source: { page, ...(ref?.kind === "table" ? { table: item as string } : {}), ...(row === undefined ? {} : { row }) },
			}));
		case "totals":
		case "fund_totals":
			return withParsedCells(schema, output as Record<string, JsonValue>, unit);
		default:
			return output;
	}
}

/**
 * One model request for one item, behind the cache. A plain function, not a tool: scripts compose the batch ops, and
 * the cache doc, not a nested task, is what makes a repeat free. At-least-once: a crash after the response and
 * before its commit pays twice.
 */
/** A model call that spent tokens and still failed: the usage rides along so traces and op totals count it. */
export class ModelCallError extends Error {
	readonly usage: Usage;

	constructor(message: string, usage: Usage) {
		super(message);
		this.name = "ModelCallError";
		this.usage = usage;
	}
}

export function callModel(api: ToolExecutionApi, workspace: Workspace, deps: LlmOpDeps, call: ModelCall, context: Context, unitOf: UnitOf = () => 1): Promise<ModelResult> {
	const provider = deps.extractModel.provider;
	const modelId = call.model ?? deps.extractModel.modelId;
	const ref = parseRef(call.item);
	const attributes = { ls_provider: provider, ls_model_name: modelId, "autodoc.op": call.op, "autodoc.schema": call.schema ?? "any", ...(ref === undefined ? {} : { "autodoc.item_ref": call.item as string }), ...sizeFields("autodoc.prompt", call.prompt) };
	return withSpan(`llm ${call.op}`, "llm", attributes, async (span) => {
		span.content({ input: { prompt: call.prompt, item: call.item } });
		let result: ModelResult;
		try {
			result = await callModelUntraced(api, workspace, deps, call, context, unitOf);
		} catch (error) {
			if (error instanceof ModelCallError) span.usage(error.usage);
			throw error;
		}
		span.setAttributes({ "autodoc.cache.hit": result.cached, ...sizeFields("autodoc.output", result.output) });
		span.usage(result.usage);
		span.content({ output: result.output });
		if (result.cached) span.setAttribute("autodoc.usd_cost", 0);
		return result;
	});
}

async function callModelUntraced(api: ToolExecutionApi, workspace: Workspace, deps: LlmOpDeps, call: ModelCall, context: Context, unitOf: UnitOf): Promise<ModelResult> {
	const schemaName = call.schema ?? "any";
	const schema = OutputSchemas[schemaName];
	const modelRef = { provider: deps.extractModel.provider, modelId: call.model ?? deps.extractModel.modelId };
	const model = api.models.getModel(modelRef.provider, modelRef.modelId);
	if (model === undefined) throw new Error(`unknown model ${modelRef.provider}/${modelRef.modelId}`);
	const key = hash([modelRef, call.prompt, schemaName, call.item]);

	const cache = await api.snapshot(LlmCache, api.conversationId, context);
	const hit = cache?.entries[key];
	if (hit !== undefined) {
		await workspace.appendTrace({ op: call.op, key, item: call.item as JsonValue, cached: true });
		return { output: hit.output, cached: true };
	}

	const request = {
		systemPrompt: SYSTEM_PROMPT,
		messages: [{ role: "user" as const, content: [{ type: "text" as const, text: call.prompt }, await itemContent(workspace, call.item)], timestamp: api.now() }],
		tools: [{ name: EMIT, description: "Return the structured answer.", parameters: schema }],
	};
	const signal = context.abortSignal;
	const response = hasApi(model, "anthropic-messages")
		? await api.models.complete(model, request, { toolChoice: { type: "tool", name: EMIT }, ...(signal === undefined ? {} : { signal }) })
		: await api.models.complete(model, request, signal === undefined ? {} : { signal });
	if (response.stopReason === "error" || response.stopReason === "aborted") throw new ModelCallError(response.errorMessage ?? `model ${response.stopReason}`, response.usage);

	const toolCall = response.content.find((block) => block.type === "toolCall");
	let raw: unknown = toolCall?.arguments;
	if (toolCall === undefined) {
		const text = response.content.filter((block) => block.type === "text").map((block) => block.text).join("");
		try {
			raw = JSON.parse(text.slice(text.indexOf("{"), text.lastIndexOf("}") + 1));
		} catch {
			throw new ModelCallError(`model answered without calling ${EMIT}: ${text.slice(0, 200)}`, response.usage);
		}
	}
	if (!Check(schema, raw)) raw = withoutBadOptionals(schema, raw);
	if (!Check(schema, raw)) {
		const problems = [...Errors(schema, raw)].slice(0, 3).map((error) => `${error.instancePath || "/"}: ${error.message}`);
		throw new ModelCallError(`model output does not match schema ${schemaName}: ${problems.join("; ")}`, response.usage);
	}
	const output = finish(schemaName, raw as JsonValue, call.item, unitOf);

	await api.commit(async (tx) => {
		const doc = await tx.doc(LlmCache, api.conversationId);
		doc.entries[key] = { output, op: call.op };
	}, context);
	await workspace.appendTrace({ op: call.op, key, item: call.item as JsonValue, model: `${modelRef.provider}/${modelRef.modelId}`, usage: response.usage, cached: false });
	return { output, usage: response.usage, cached: false };
}

export const ZERO_USAGE: Usage = { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, totalTokens: 0, cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 } };

export function addUsage(total: Usage, usage: Usage | undefined): Usage {
	if (usage === undefined) return total;
	return {
		input: total.input + usage.input,
		output: total.output + usage.output,
		cacheRead: total.cacheRead + usage.cacheRead,
		cacheWrite: total.cacheWrite + usage.cacheWrite,
		totalTokens: total.totalTokens + usage.totalTokens,
		cost: {
			input: total.cost.input + usage.cost.input,
			output: total.cost.output + usage.cost.output,
			cacheRead: total.cost.cacheRead + usage.cost.cacheRead,
			cacheWrite: total.cost.cacheWrite + usage.cost.cacheWrite,
			total: total.cost.total + usage.cost.total,
		},
	};
}

/** Run `fn` over `items` with at most `limit` in flight; results keep item order. */
export async function pool<T, R>(items: readonly T[], limit: number, fn: (item: T, index: number) => Promise<R>): Promise<R[]> {
	const results: R[] = new Array(items.length);
	let next = 0;
	const worker = async () => {
		while (next < items.length) {
			const index = next++;
			results[index] = await fn(items[index]!, index);
		}
	};
	await Promise.all(Array.from({ length: Math.min(limit, items.length) }, worker));
	return results;
}

type Settled = { value: JsonValue } | { error: string };

/** Per-item failures stay in place as `{ error, item }`, so one bad page never sinks the batch. */
function placeFailures(items: readonly unknown[], settled: readonly Settled[]): JsonValue[] {
	return settled.map((result, index) => ("error" in result ? { error: result.error, item: items[index] as JsonValue } : result.value));
}

/** The batch ops share this: run calls through the pool, sum usage, tag it with the op in `details`. */
class Batch {
	usage = ZERO_USAGE;
	cached = 0;
	failed = 0;
	readonly api: ToolExecutionApi;
	readonly workspace: Workspace;
	readonly deps: LlmOpDeps;
	readonly op: string;
	readonly unitOf: UnitOf;
	readonly context: Context;

	constructor(api: ToolExecutionApi, workspace: Workspace, deps: LlmOpDeps, op: string, unitOf: UnitOf, context: Context) {
		this.api = api;
		this.workspace = workspace;
		this.deps = deps;
		this.op = op;
		this.unitOf = unitOf;
		this.context = context;
	}

	async one(call: Omit<ModelCall, "op">): Promise<Settled> {
		try {
			const result = await callModel(this.api, this.workspace, this.deps, { op: this.op, ...call }, this.context, this.unitOf);
			this.usage = addUsage(this.usage, result.usage);
			if (result.cached) this.cached++;
			return { value: result.output };
		} catch (error) {
			if (error instanceof ModelCallError) this.usage = addUsage(this.usage, error.usage);
			if (this.context.abortSignal?.aborted) throw error;
			this.failed++;
			return { error: error instanceof Error ? error.message : String(error) };
		}
	}

	map<T>(items: readonly T[], fn: (item: T, index: number) => Promise<Settled>): Promise<Settled[]> {
		return pool(items, this.deps.concurrency ?? 4, fn);
	}

	result(structuredOutput: JsonValue, items: number) {
		const summary = `${this.op}: ${items} items, ${this.cached} cached, ${this.failed} failed, $${this.usage.cost.total.toFixed(4)}`;
		return {
			output: [{ type: "text" as const, text: summary }],
			structuredOutput,
			usage: this.usage,
			details: { op: this.op, items, cached: this.cached, failed: this.failed, usage: this.usage as unknown as JsonValue },
		};
	}
}

function gleanPrompt(prompt: string, previous: JsonValue): string {
	return `${prompt}\n\nYour previous answer for this item was:\n${JSON.stringify(previous)}\n\nCheck it against the item: fix wrong values, add any rows you missed, and remove rows that are not there. Return the complete corrected answer.`;
}

/** Group key for resolve blocking: case, punctuation and spacing folded. */
function blockKey(record: unknown, field: string): string {
	const value = record !== null && typeof record === "object" ? (record as Record<string, unknown>)[field] : undefined;
	return String(value ?? "")
		.toLowerCase()
		.replace(/[^\p{L}\p{N}]+/gu, " ")
		.trim();
}

/** Deterministic merge: the longest string per field, every other field from the first record. */
function mergeRecords(records: readonly Record<string, JsonValue>[]): Record<string, JsonValue> {
	const merged = { ...records[0]! };
	for (const record of records.slice(1)) {
		for (const [field, value] of Object.entries(record)) {
			const current = merged[field];
			if (current === undefined || current === null) merged[field] = value;
			else if (typeof current === "string" && typeof value === "string" && value.length > current.length) merged[field] = value;
		}
	}
	return merged;
}

export function createLlmOps(deps: LlmOpDeps): ToolRegistration[] {
	const open = async (api: ToolExecutionApi, op: string, context: Context) => {
		const { workspace } = await jobSandbox(api, deps.sandboxes, context);
		const profile = await workspace.profile();
		const unitOf: UnitOf = (page) => profile?.pages.find((candidate) => candidate.n === page)?.unit ?? 1;
		return new Batch(api, workspace, deps, op, unitOf, context);
	};

	const llmMap = defineTool({
		name: "llm_map",
		description:
			"Apply a prompt to each item; one result per item, in order. `glean` rounds re-show the item with the first answer and ask for corrections and missed rows. With an extraction schema (holding_rows, fund_rows, totals, fund_totals) the prompt is fixed by the host: pass `hints`, not `prompt`. With holding_rows each result is the row list with `source` filled from the ref.",
		parameters: Type.Object({
			...Common,
			prompt: Type.Optional(Type.String({ description: "Instructions for schema any, yes_no, same_entity or none. Extraction schemas use a fixed host prompt and reject this." })),
			hints: Type.Optional(Type.Array(Type.String({ maxLength: 200 }), { maxItems: 4, description: "Column notes for an extraction schema, such as which column holds shares." })),
			schema: Type.Optional(SchemaName),
			glean: Type.Optional(Type.Number({ maximum: 2 })),
		}),
		structuredOutputSchema: Items,
		replay: "safe",
		callers: ["tools"],
		execute: async (args, api, context) => {
			const schema = args.schema as OutputSchemaName | undefined;
			const prompt = extractPrompt(schema, args.prompt, args.hints);
			const batch = await open(api, "llm_map", context);
			const settled = await batch.map(args.items, async (item) => {
				let result = await batch.one({ prompt, item, schema, model: args.model });
				for (let round = 0; round < (args.glean ?? 0) && "value" in result; round++) {
					result = await batch.one({ prompt: gleanPrompt(prompt, result.value), item, schema, model: args.model });
				}
				return result;
			});
			return batch.result(placeFailures(args.items, settled), args.items.length);
		},
	});

	const llmFilter = defineTool({
		name: "llm_filter",
		description: "Keep the items for which the prompt's yes/no question is yes.",
		parameters: Type.Object(Common),
		structuredOutputSchema: Items,
		replay: "safe",
		callers: ["tools"],
		execute: async (args, api, context) => {
			const batch = await open(api, "llm_filter", context);
			const settled = await batch.map(args.items, (item) => batch.one({ prompt: `${args.prompt}\nAnswer yes or no.`, item, schema: "yes_no", model: args.model }));
			const kept = args.items.filter((_item, index) => {
				const result = settled[index]!;
				return "value" in result && (result.value as { answer: boolean }).answer;
			});
			return batch.result(kept as JsonValue[], args.items.length);
		},
	});

	const llmReduce = defineTool({
		name: "llm_reduce",
		description: "Fold items into one value in chunks, carrying the running value forward.",
		parameters: Type.Object({ ...Common, schema: Type.Optional(SchemaName), chunkSize: Type.Optional(Type.Number()) }),
		structuredOutputSchema: Type.Unknown(),
		replay: "safe",
		callers: ["tools"],
		execute: async (args, api, context) => {
			const batch = await open(api, "llm_reduce", context);
			const size = Math.max(1, args.chunkSize ?? 20);
			let running: JsonValue = null;
			for (let start = 0; start < args.items.length; start += size) {
				const chunk = args.items.slice(start, start + size);
				const contents = await Promise.all(chunk.map((item) => itemContent(batch.workspace, item)));
				const text = contents.map((content, index) => (content.type === "text" ? content.text : `[image ${chunk[index] as string} omitted]`)).join("\n---\n");
				const prompt = `${args.prompt}\n\nRunning value so far:\n${JSON.stringify(running)}\n\nNext items:\n${text}`;
				const result = await batch.one({ prompt, item: { chunk: start / size }, schema: args.schema as OutputSchemaName | undefined, model: args.model });
				if ("error" in result) throw new Error(`llm_reduce chunk ${start / size}: ${result.error}`);
				running = result.value;
			}
			return batch.result(running, args.items.length);
		},
	});

	/**
	 * Merge records that name the same thing: a holding split across a page break, or "Company A" vs "Company A, Inc.".
	 * Candidates share a `blockBy` key; adjacent candidates in a block are compared by the model and grouped by
	 * union-find. Money fields keep the first record's values, so a wrong "same" never doubles a number.
	 */
	const llmResolve = defineTool({
		name: "llm_resolve",
		description: "Group records that refer to the same entity and merge each group. Returns the merged records, in first-seen order.",
		parameters: Type.Object({ ...Common, blockBy: Type.String() }),
		structuredOutputSchema: Items,
		replay: "safe",
		callers: ["tools"],
		execute: async (args, api, context) => {
			const batch = await open(api, "llm_resolve", context);
			const records = args.items as Record<string, JsonValue>[];
			const parent = records.map((_record, index) => index);
			const find = (i: number): number => (parent[i] === i ? i : (parent[i] = find(parent[i]!)));
			const blocks = new Map<string, number[]>();
			records.forEach((record, index) => {
				const key = blockKey(record, args.blockBy);
				blocks.set(key, [...(blocks.get(key) ?? []), index]);
			});
			const pairs = [...blocks.values()].flatMap((members) => members.slice(1).map((b, i) => [members[i]!, b] as const));
			const verdicts = await batch.map(pairs, ([a, b]) =>
				batch.one({ prompt: args.prompt, item: { a: records[a], b: records[b] }, schema: "same_entity", model: args.model }),
			);
			pairs.forEach(([a, b], index) => {
				const verdict = verdicts[index]!;
				if ("value" in verdict && (verdict.value as { same: boolean }).same) parent[find(b)] = find(a);
			});
			const groups = new Map<number, Record<string, JsonValue>[]>();
			records.forEach((record, index) => {
				const root = find(index);
				groups.set(root, [...(groups.get(root) ?? []), record]);
			});
			return batch.result([...groups.values()].map(mergeRecords), records.length);
		},
	});

	return [llmMap, llmFilter, llmReduce, llmResolve];
}
