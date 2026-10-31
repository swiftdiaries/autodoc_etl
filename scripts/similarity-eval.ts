// Leave-one-out retrieval over profiled corpus PDFs: for each document, does the most similar other document share its
// layout family? Profiles come from inspect_pdf, one <doc>.json per PDF in the directory given as the first argument.
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { layoutSimilarity, type DocProfile } from "../src/domain.ts";

const dir = process.argv[2] ?? "work/profiles";
const docs = readdirSync(dir)
	.filter((file) => file.endsWith(".json"))
	.map((file) => ({ name: file.replace(/\.json$/, ""), profile: JSON.parse(readFileSync(join(dir, file), "utf8")) as DocProfile }));

/** synth-NN-<style>-… groups by its table style; every other generator groups by its prefix. */
function family(name: string): string {
	const [prefix, , style] = name.split("-");
	return prefix === "synth" ? `synth-${style}` : prefix!;
}
const modality = (profile: DocProfile) => (profile.pages.some((page) => page.hasTextLayer) ? "text" : "scan");

const scorers: Record<string, (a: DocProfile, b: DocProfile) => number> = {
	layoutSimilarity,
	pageCountOnly: (a, b) => Math.min(a.pageCount, b.pageCount) / Math.max(a.pageCount, b.pageCount),
	modalityOnly: (a, b) => Number(modality(a) === modality(b)) + Math.random() * 1e-6,
};

for (const [label, score] of Object.entries(scorers)) {
	let family1 = 0;
	let exact1 = 0;
	let mrr = 0;
	const misses: string[] = [];
	for (const doc of docs) {
		const ranked = docs
			.filter((other) => other !== doc)
			.map((other) => ({ other, s: score(doc.profile, other.profile) }))
			.sort((x, y) => y.s - x.s);
		const same = (other: (typeof docs)[number]) => family(other.name) === family(doc.name);
		const peers = ranked.filter(({ other }) => same(other));
		if (peers.length === 0) continue;
		const top = ranked[0]!.other;
		if (same(top)) family1++;
		else misses.push(`${doc.name} -> ${top.name}`);
		if (same(top) && modality(top.profile) === modality(doc.profile)) exact1++;
		mrr += 1 / (ranked.findIndex(({ other }) => same(other)) + 1);
	}
	const n = docs.filter((doc) => docs.some((other) => other !== doc && family(other.name) === family(doc.name))).length;
	console.log(`${label}: top1 family ${family1}/${n}, top1 family+modality ${exact1}/${n}, MRR ${(mrr / n).toFixed(3)}`);
	if (label === "layoutSimilarity") for (const miss of misses) console.log(`  miss ${miss}`);
}
