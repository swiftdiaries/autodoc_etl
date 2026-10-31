import { Type } from "@earendil-works/pi-ai";
import { defineTool } from "@earendil-works/pi-durable";

const Issue = Type.Object({
	severity: Type.Union([Type.Literal("high"), Type.Literal("medium")]),
	type: Type.String(),
	field: Type.String(),
	message: Type.String(),
});

/**
 * No model. Two kinds of check:
 * - Consistency within the rows: schema, FV - cost = UGL, subtotals.
 * - Completeness against facts the rows can't fake: sum of emitted FV and cost equals the printed grand totals within
 *   rounding, every SOI page in `totals.soiPages` contributes rows, emitted row count is near the candidate row count of
 *   the SOI tables from `inspect_pdf`, and grand FV reconciles to partners' capital net of other assets and liabilities.
 *   An empty or truncated result fails here, not just a malformed one.
 */
export const validate = defineTool({
	name: "validate",
	description: "Check a result for consistency and completeness. Returns issues; empty means valid.",
	parameters: Type.Object({ target: Type.String(), result: Type.Unknown() }),
	structuredOutputSchema: Type.Array(Issue),
	replay: "safe",
	callers: ["tools"],
	execute: async () => {
		throw new Error("not implemented");
	},
});

/**
 * Runs `validate` and refuses on high-severity issues; otherwise commits the result to the Job doc and the script to
 * the pipeline library. It does not end the run: a nested call's `control` never reaches the generation. The run ends
 * when the model answers, and the `onYield` guard in harness.ts sends it back to work while no result is committed.
 */
export const emitResult = defineTool({
	name: "emit_result",
	description: "Submit the final result. Rejected with the issues if validation finds high-severity ones.",
	parameters: Type.Object({ target: Type.String(), result: Type.Unknown() }),
	structuredOutputSchema: Type.Object({ accepted: Type.Boolean(), issues: Type.Array(Issue) }),
	callers: ["tools"],
	execute: async () => {
		throw new Error("not implemented");
	},
});

export const checkOps = [validate, emitResult];
