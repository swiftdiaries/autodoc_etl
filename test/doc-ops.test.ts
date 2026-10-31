import { copyFile, mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { BACKGROUND_CONTEXT } from "@earendil-works/chord/context";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { inspectPdf, peek, renderPage, runPy } from "../src/ops/doc-ops.ts";
import { Workspace } from "../src/ops/workspace.ts";
import { localProvider } from "../src/sandbox/local.ts";
import type { Sandbox } from "../src/sandbox/provider.ts";

const CORPUS = new URL("../evals/synth/corpus/", import.meta.url);
const context = BACKGROUND_CONTEXT;
const dirs: string[] = [];

async function workspaceFor(pdf: string): Promise<{ sandbox: Sandbox; workspace: Workspace }> {
	const hostDir = await mkdtemp(join(process.env.TMPDIR ?? tmpdir(), "autodoc-test-"));
	dirs.push(hostDir);
	await copyFile(new URL(pdf, CORPUS), join(hostDir, "input.pdf"));
	const sandbox = await localProvider.open({ provider: "local", hostDir, allowedHosts: [] }, context);
	return { sandbox, workspace: new Workspace(hostDir) };
}

afterAll(async () => {
	for (const dir of dirs) await rm(dir, { recursive: true, force: true });
});

describe("doc ops on the synthetic corpus", () => {
	let text: Awaited<ReturnType<typeof workspaceFor>>;
	beforeAll(async () => {
		text = await workspaceFor("synth-01-boxed-fof-asset_class.pdf");
	}, 180_000);

	it("inspect_pdf finds one table on each SOI page with the unit from the header", async () => {
		const profile = await inspectPdf(text.sandbox, context);
		expect(profile.pageCount).toBe(13);
		const soi = profile.pages.filter((p) => /schedule of investments/i.test(p.head[0] ?? ""));
		expect(soi.map((p) => p.n)).toEqual([4, 5, 6, 7, 8, 9]);
		for (const page of soi) {
			expect(page.hasTextLayer).toBe(true);
			expect(page.tables.map((t) => t.ref)).toEqual([`table:${page.n}:0`]);
			expect(page.unit).toBe(1_000_000);
		}
		const candidates = soi.flatMap((p) => p.tables).reduce((sum, t) => sum + t.rows, 0);
		expect(candidates).toBeGreaterThanOrEqual(175);
		expect(candidates).toBeLessThanOrEqual(185);
		expect(profile.pages[0]!.tables).toEqual([]);
	}, 120_000);

	it("peek shows numbered table rows with the printed cells and respects maxChars", async () => {
		const rows = await peek(text.workspace, "table:4:0");
		expect(rows).toContain("r2\tAlder Buyout Partners III, L.P., Co-investment interest\t\t$ 80.0\t$ 54.8");
		const short = await peek(text.workspace, "page:4", 100);
		expect(short.startsWith("Schedule of Investments")).toBe(true);
		expect(short).toContain("[cut at 100 of");
	});

	it("py resolves table refs to rows and returns RESULT", async () => {
		const result = await runPy(text.sandbox, text.workspace, "RESULT = [r[0] for r in ITEMS[0] if r[2].startswith('$')]", ["table:4:0"], context);
		expect(result).toEqual(["Alder Buyout Partners III, L.P., Co-investment interest"]);
	}, 60_000);
});

describe("doc ops on a scanned document", () => {
	it("reports no text layer and renders a page image for vision ops", async () => {
		const { sandbox, workspace } = await workspaceFor("synth-03-boxed-credit-flat.pdf");
		const profile = await inspectPdf(sandbox, context);
		expect(profile.pages.every((p) => !p.hasTextLayer && p.tables.length === 0)).toBe(true);
		expect(await renderPage(sandbox, 4, 72, context)).toBe("image:4");
		const png = await readFile(workspace.artifact("image-4.png"));
		expect(png.subarray(1, 4).toString()).toBe("PNG");
		expect((await workspace.image(4)).mimeType).toBe("image/png");
	}, 120_000);
});
