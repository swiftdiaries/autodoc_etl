import { parse, type Token, tokTypes } from "acorn";
import { type DocProfile, layoutSimilarity, type StoredPipeline, type Target } from "./domain.ts";

/** Characters allowed across every string and template literal of a stored script. */
export const MAX_LITERAL_CHARS = 3000;

/**
 * What survives of a script before it enters the shared library: code, not prose. The script is tokenized (codemode
 * runs it as an async function body, so top-level `await` and `return` parse), every comment is cut by source range,
 * and a script whose literals together exceed MAX_LITERAL_CHARS, or that does not parse, is not stored at all. A
 * document that talked the agent into writing instructions into its script then has at most a few short strings to
 * carry them in. The real boundaries are the library's scope and the fact that a script can only call our tools.
 */
export function sanitizeScript(script: string): string | undefined {
	const comments: [number, number][] = [];
	let literalChars = 0;
	try {
		parse(script, {
			ecmaVersion: "latest",
			sourceType: "module",
			allowAwaitOutsideFunction: true,
			allowReturnOutsideFunction: true,
			onComment: (_block: boolean, _text: string, start: number, end: number) => {
				comments.push([start, end]);
			},
			onToken: (token: Token) => {
				if (token.type === tokTypes.string || token.type === tokTypes.template) literalChars += token.end - token.start;
			},
		});
	} catch {
		return undefined;
	}
	if (literalChars > MAX_LITERAL_CHARS) return undefined;
	let out = "";
	let cursor = 0;
	for (const [start, end] of comments) {
		out += script.slice(cursor, start);
		cursor = end;
	}
	out += script.slice(cursor);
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
