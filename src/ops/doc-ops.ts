import { createHash } from "node:crypto";
import type { JsonValue } from "@earendil-works/chord";
import type { Context } from "@earendil-works/chord/context";
import { Type } from "@earendil-works/pi-ai";
import { defineTool, type ToolExecutionApi, type ToolRegistration } from "@earendil-works/pi-durable";
import { DocProfile, Job, Ref } from "../domain.ts";
import { GUEST_OPS_DIR, GUEST_PYTHON, type Sandbox, type SandboxRegistry } from "../sandbox/provider.ts";
import { withSpan } from "../telemetry.ts";
import { parseRef, Workspace } from "./workspace.ts";

export interface DocOpDeps {
	sandboxes: SandboxRegistry;
}

/** The calling job's sandbox and workspace, from the Job doc written in the creating commit. */
export async function jobSandbox(api: ToolExecutionApi, sandboxes: SandboxRegistry, context: Context): Promise<{ sandbox: Sandbox; workspace: Workspace }> {
	const job = await api.snapshot(Job, api.conversationId, context);
	if (job?.sandbox === undefined) throw new Error("no sandbox on this job");
	return { sandbox: await sandboxes.resolve(job.sandbox, context), workspace: new Workspace(job.sandbox.hostDir) };
}

/** Run `/opt/autodoc/<op>.py <json args>` and parse its stdout JSON. A non-zero exit throws with the stderr tail. */
export async function runOp(sandbox: Sandbox, op: string, args: JsonValue, context: Context, timeoutMs = 120_000): Promise<unknown> {
	const run = await withSpan<unknown>(`sandbox ${op}`, "tool", { "autodoc.op": op, "autodoc.sandbox.provider": sandbox.spec.provider }, async (span) => {
		span.content({ input: args });
		const exec = await sandbox.exec([GUEST_PYTHON, `${GUEST_OPS_DIR}/${op}.py`, JSON.stringify(args)], { timeoutMs }, context);
		span.setAttributes({ "autodoc.exit_code": exec.exitCode, "autodoc.stdout.size": exec.stdout.length, "autodoc.stderr.size": exec.stderr.length });
		if (exec.exitCode !== 0) {
			span.content({ output: exec.stderr.trim().split("\n").slice(-8).join("\n") });
			throw new Error(`${op} failed (exit ${exec.exitCode}): ${exec.stderr.trim().split("\n").slice(-8).join("\n")}`);
		}
		try {
			const parsed = JSON.parse(exec.stdout) as unknown;
			span.content({ output: parsed });
			return parsed;
		} catch {
			span.content({ output: exec.stdout.slice(-400) });
			throw new Error(`${op} printed no JSON: ${exec.stdout.slice(-400)}`);
		}
	});
	return run;
}

export async function inspectPdf(sandbox: Sandbox, context: Context): Promise<DocProfile> {
	return (await runOp(sandbox, "inspect_pdf", {}, context)) as DocProfile;
}

export async function renderPage(sandbox: Sandbox, page: number, dpi: number | undefined, context: Context): Promise<Ref> {
	return (await runOp(sandbox, "render_page", { page, ...(dpi === undefined ? {} : { dpi }) }, context, 60_000)) as Ref;
}

/** Refs become content before Python sees them; the job rides in a file so argv never carries page text. */
export async function runPy(sandbox: Sandbox, workspace: Workspace, code: string, items: readonly unknown[], context: Context): Promise<unknown> {
	const resolved = await Promise.all(items.map(async (item) => {
		const ref = parseRef(item);
		return ref === undefined ? (item as JsonValue) : workspace.value(ref);
	}));
	const id = createHash("sha256").update(JSON.stringify([code, resolved])).digest("hex").slice(0, 16);
	const job = await workspace.writeArtifact(`py-${id}.json`, { code, items: resolved });
	return runOp(sandbox, "py", { job }, context);
}

export async function peek(workspace: Workspace, ref: Ref, maxChars = 2000): Promise<string> {
	const parsed = parseRef(ref)!;
	if (parsed.kind === "image") return `[${ref}: PNG; pass it to an LLM op instead]`;
	const text = (await workspace.content(parsed)) as string;
	return text.length > maxChars ? `${text.slice(0, maxChars)}\n[cut at ${maxChars} of ${text.length} chars]` : text;
}

function summarize(profile: DocProfile): string {
	const withTables = profile.pages.filter((p) => p.tables.length > 0).map((p) => p.n);
	const scanned = profile.pages.filter((p) => !p.hasTextLayer).map((p) => p.n);
	return `${profile.pageCount} pages; tables on ${withTables.join(",") || "none"}; no text layer on ${scanned.join(",") || "none"}`;
}

/**
 * Doc ops run `/opt/autodoc/<op>.py` in the job's sandbox. They write content under `artifacts/` in the workspace and
 * return refs plus short summaries, never full page text. Deterministic over the same input, so replay-safe. `peek`
 * reads the artifacts on the host side of the mount, so it needs no sandbox round trip.
 */
export function createDocOps(deps: DocOpDeps): ToolRegistration[] {
	const inspect = defineTool({
		name: "inspect_pdf",
		description: "Profile input.pdf: per page, text-layer presence, tables (as refs with header and candidate row count), first lines, unit.",
		parameters: Type.Object({}),
		structuredOutputSchema: DocProfile,
		replay: "safe",
		callers: ["tools"],
		execute: async (_args, api, context) => {
			const { sandbox } = await jobSandbox(api, deps.sandboxes, context);
			const profile = await inspectPdf(sandbox, context);
			return { output: [{ type: "text", text: summarize(profile) }], structuredOutput: profile };
		},
	});

	const peekTool = defineTool({
		name: "peek",
		description: "Up to maxChars of a page's text or a table's numbered rows, for deciding what to do next. Run inspect_pdf first.",
		parameters: Type.Object({ ref: Ref, maxChars: Type.Optional(Type.Number({ maximum: 4000 })) }),
		structuredOutputSchema: Type.String(),
		replay: "safe",
		callers: ["tools"],
		execute: async (args, api, context) => {
			const { workspace } = await jobSandbox(api, deps.sandboxes, context);
			const text = await peek(workspace, args.ref, args.maxChars);
			return { output: [{ type: "text", text }], structuredOutput: text };
		},
	});

	const render = defineTool({
		name: "render_page",
		description: "Render a page to PNG for vision LLM ops; returns an image ref.",
		parameters: Type.Object({ page: Type.Number(), dpi: Type.Optional(Type.Number()) }),
		structuredOutputSchema: Ref,
		replay: "safe",
		callers: ["tools"],
		execute: async (args, api, context) => {
			const { sandbox } = await jobSandbox(api, deps.sandboxes, context);
			const ref = await renderPage(sandbox, args.page, args.dpi, context);
			return { output: [{ type: "text", text: ref }], structuredOutput: ref };
		},
	});

	const py = defineTool({
		name: "py",
		description: "Run Python in the sandbox. ITEMS holds the passed items with refs resolved (page text, table rows, image path); assign RESULT.",
		parameters: Type.Object({ code: Type.String(), items: Type.Array(Type.Unknown()) }),
		structuredOutputSchema: Type.Unknown(),
		replay: "safe",
		callers: ["tools"],
		execute: async (args, api, context) => {
			const { sandbox, workspace } = await jobSandbox(api, deps.sandboxes, context);
			const result = (await runPy(sandbox, workspace, args.code, args.items, context)) as JsonValue;
			return { output: [{ type: "text", text: JSON.stringify(result).slice(0, 2000) }], structuredOutput: result ?? null };
		},
	});

	return [inspect, peekTool, render, py];
}
