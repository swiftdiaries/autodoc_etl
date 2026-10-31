import { type DocProfile, layoutSimilarity, type StoredPipeline, type Target } from "./domain.ts";

export const MAX_STRING_LITERAL = 200;

/**
 * What survives of a script before it enters the shared library: code, not prose. Comments go, and a string literal
 * longer than MAX_STRING_LITERAL is cut, so a document that talked the agent into writing instructions into its
 * script cannot carry them into another document's prompt. Regex literals are left alone; a `/` inside one that looks
 * like a comment start costs at most the rest of that line.
 */
export function sanitizeScript(script: string): string {
	let out = "";
	let i = 0;
	while (i < script.length) {
		const ch = script[i]!;
		const next = script[i + 1];
		if (ch === "/" && next === "/") {
			const end = script.indexOf("\n", i);
			i = end === -1 ? script.length : end;
			continue;
		}
		if (ch === "/" && next === "*") {
			const end = script.indexOf("*/", i + 2);
			i = end === -1 ? script.length : end + 2;
			continue;
		}
		if (ch === '"' || ch === "'" || ch === "`") {
			let j = i + 1;
			while (j < script.length && script[j] !== ch) j += script[j] === "\\" ? 2 : 1;
			const literal = script.slice(i + 1, j);
			out += ch + (literal.length > MAX_STRING_LITERAL ? `${literal.slice(0, MAX_STRING_LITERAL)}…` : literal) + ch;
			i = j + 1;
			continue;
		}
		out += ch;
		i++;
	}
	return out
		.split("\n")
		.map((line) => line.trimEnd())
		.filter((line, index, lines) => line !== "" || lines[index - 1] !== "")
		.join("\n")
		.trim();
}

export type Similarity = (a: DocProfile, b: DocProfile) => number;

/** Top-k stored scripts of this scope and target, by similarity. A similarity that throws (the TODO) yields no examples. */
export function pickExamples(
	pipelines: readonly StoredPipeline[],
	job: { target: Target; scope: string; profile: DocProfile | undefined },
	k: number,
	similarity: Similarity = layoutSimilarity,
): StoredPipeline[] {
	const candidates = pipelines.filter((pipeline) => pipeline.target === job.target && pipeline.scope === job.scope);
	if (job.profile === undefined || candidates.length === 0) return [];
	const profile = job.profile;
	try {
		return candidates
			.map((pipeline) => ({ pipeline, score: similarity(profile, pipeline.profile) }))
			.sort((a, b) => b.score - a.score)
			.slice(0, k)
			.map((scored) => scored.pipeline);
	} catch {
		return [];
	}
}
