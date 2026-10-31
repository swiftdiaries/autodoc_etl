import { Type } from "@earendil-works/pi-ai";
import type { JsonValue } from "@earendil-works/chord";
import type { Context } from "@earendil-works/chord/context";
import type { Usage } from "@earendil-works/pi-ai";
import { defineDoc, defineTool, type ToolExecutionApi } from "@earendil-works/pi-durable";

/** A ref (resolved to content on the host) or a small JSON value built by the script. */
const Items = Type.Array(Type.Unknown());
const Common = {
	items: Items,
	prompt: Type.String({ description: "Instructions. The item's content is appended; image refs are sent as images." }),
	model: Type.Optional(Type.String({ description: "Model id; defaults to the job's extraction model." })),
};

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

/**
 * One model request for one item, behind the cache. A plain function, not a tool: scripts compose the batch ops, and
 * the cache doc, not a nested task, is what makes a repeat free. At-least-once: a crash after the response and
 * before its commit pays twice.
 *
 * pseudocode:
 *   key = hash(model, prompt, schema, item); hit = LlmCache.entries[key] -> return it
 *   content = isRef(item) ? resolve(item) : JSON.stringify(item)
 *   response = api.models request with one forced tool whose parameters are the named schema
 *   commit LlmCache.entries[key] = { output, op }; append { op, key, item, usage } to artifacts/trace.jsonl
 */
export async function callModel(
	_api: ToolExecutionApi,
	_call: { op: string; prompt: string; item: unknown; schema?: string; model?: string },
	_context: Context,
): Promise<{ output: unknown; usage?: Usage }> {
	throw new Error("not implemented");
}

// pseudocode shared by the batch ops:
//   results = await pool(items, concurrency, (item) => callModel(api, { op, prompt, item, schema, model }, context))
//   return the summed usage tagged by op name in `details`, so cost is attributable per op
//   failed items come back as { error, item } in place, so one bad page never sinks the batch

export const llmMap = defineTool({
	name: "llm_map",
	description:
		"Apply a prompt to each item; one result per item, in order. `glean` rounds re-show the item with the first answer and ask for corrections and missed rows.",
	parameters: Type.Object({ ...Common, schema: Type.Optional(Type.String()), glean: Type.Optional(Type.Number({ maximum: 2 })) }),
	structuredOutputSchema: Items,
	replay: "safe",
	callers: ["tools"],
	execute: async () => {
		throw new Error("not implemented");
	},
});

export const llmFilter = defineTool({
	name: "llm_filter",
	description: "Keep the items for which the prompt's yes/no question is yes.",
	parameters: Type.Object(Common),
	structuredOutputSchema: Items,
	replay: "safe",
	callers: ["tools"],
	execute: async () => {
		throw new Error("not implemented");
	},
});

export const llmReduce = defineTool({
	name: "llm_reduce",
	description: "Fold items into one value in chunks, carrying the running value forward.",
	parameters: Type.Object({ ...Common, schema: Type.Optional(Type.String()), chunkSize: Type.Optional(Type.Number()) }),
	structuredOutputSchema: Type.Unknown(),
	replay: "safe",
	callers: ["tools"],
	execute: async () => {
		throw new Error("not implemented");
	},
});

/**
 * Merge records that name the same thing: a holding split across a page break, or "Company A" vs "Company A, Inc.".
 * pseudocode: block candidates by a cheap key the script passes (`blockBy` field), callModel per candidate pair, union-find.
 */
export const llmResolve = defineTool({
	name: "llm_resolve",
	description: "Group records that refer to the same entity and merge each group. Returns the merged records.",
	parameters: Type.Object({ ...Common, blockBy: Type.String() }),
	structuredOutputSchema: Items,
	replay: "safe",
	callers: ["tools"],
	execute: async () => {
		throw new Error("not implemented");
	},
});

export const llmOps = [llmMap, llmFilter, llmReduce, llmResolve];
