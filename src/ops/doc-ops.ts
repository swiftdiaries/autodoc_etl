import { Type } from "@earendil-works/pi-ai";
import { defineTool } from "@earendil-works/pi-durable";
import { DocProfile, Ref } from "../domain.ts";

/**
 * Doc ops run `/opt/autodoc/<op>.py` in the job's sandbox. They write content under `artifacts/` in the workspace and
 * return refs plus short summaries, never full page text. Deterministic over the same input, so replay-safe.
 *
 * pseudocode for each:
 *   sandbox = await sandboxFor(api)          // from the Job doc via SandboxRegistry
 *   run = await sandbox.exec(["python3", `/opt/autodoc/${op}.py`, JSON.stringify(args)], {}, context)
 *   if run.exitCode !== 0 -> throw with the stderr tail
 *   return { output: [summary], structuredOutput: JSON.parse(run.stdout) }
 */

export const inspectPdf = defineTool({
	name: "inspect_pdf",
	description: "Profile input.pdf: per page, text-layer presence, tables (as refs with header and row count), first lines, unit.",
	parameters: Type.Object({}),
	structuredOutputSchema: DocProfile,
	replay: "safe",
	callers: ["tools"],
	execute: async () => {
		throw new Error("not implemented");
	},
});

/** The script's only way to look at content. Bounded, so a curious script can't pull a whole document through itself. */
export const peek = defineTool({
	name: "peek",
	description: "Up to maxChars of a page's text or a table's rows, for deciding what to do next.",
	parameters: Type.Object({ ref: Ref, maxChars: Type.Optional(Type.Number({ maximum: 4000 })) }),
	structuredOutputSchema: Type.String(),
	replay: "safe",
	callers: ["tools"],
	execute: async () => {
		throw new Error("not implemented");
	},
});

export const renderPage = defineTool({
	name: "render_page",
	description: "Render a page to PNG for vision LLM ops; returns an image ref.",
	parameters: Type.Object({ page: Type.Number(), dpi: Type.Optional(Type.Number()) }),
	structuredOutputSchema: Ref,
	replay: "safe",
	callers: ["tools"],
	execute: async () => {
		throw new Error("not implemented");
	},
});

/** Escape hatch for transforms easier in Python. Refs resolve to content as `ITEMS`; the code assigns `RESULT`. */
export const py = defineTool({
	name: "py",
	description: "Run Python in the sandbox. ITEMS holds the resolved refs or JSON values passed; assign RESULT.",
	parameters: Type.Object({ code: Type.String(), items: Type.Array(Type.Unknown()) }),
	structuredOutputSchema: Type.Unknown(),
	replay: "safe",
	callers: ["tools"],
	execute: async () => {
		throw new Error("not implemented");
	},
});

export const docOps = [inspectPdf, peek, renderPage, py];
