import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { BACKGROUND_CONTEXT, type Context } from "@earendil-works/chord/context";
import { type AssistantMessage, createModels, type FauxProviderHandle, type FauxResponseStep, fauxAssistantMessage, fauxProvider, fauxText, fauxToolCall } from "@earendil-works/pi-ai";
import { type JsonObject, MemoryStorage } from "@earendil-works/pi-durable";
import { type Autodoc, type AutodocOptions, openAutodoc } from "../src/harness.ts";
import { localProvider } from "../src/sandbox/local.ts";

export const context: Context = BACKGROUND_CONTEXT;
export const CORPUS = new URL("../evals/synth/corpus/", import.meta.url);
export const SYNTH_01 = new URL("synth-01-boxed-fof-asset_class.pdf", CORPUS).pathname;

export interface TestAutodoc {
	app: Autodoc;
	faux: FauxProviderHandle;
	workRoot: string;
	close(): Promise<void>;
}

/** An Autodoc over memory storage, the local sandbox, and a scripted faux model for both the agent and the LLM ops. */
export async function openTestAutodoc(options: Partial<AutodocOptions> = {}, responses: FauxResponseStep[] = []): Promise<TestAutodoc> {
	const faux = fauxProvider({ models: [{ id: "faux-1", input: ["text", "image"], cost: { input: 1, output: 2, cacheRead: 0, cacheWrite: 0 } }] });
	const models = createModels();
	models.setProvider(faux.provider);
	// Queued before the open, because a Harness that finds pending work calls the model as it opens.
	faux.setResponses(responses);
	const workRoot = await mkdtemp(join(process.env.TMPDIR ?? tmpdir(), "autodoc-work-"));
	const app = await openAutodoc(
		{
			storage: new MemoryStorage(),
			models,
			sandboxes: [localProvider],
			defaultSandbox: "local",
			agentModel: { provider: "faux", modelId: "faux-1" },
			workRoot,
			...options,
		},
		context,
	);
	return {
		app,
		faux,
		workRoot,
		async close() {
			await app.close(context);
			await rm(workRoot, { recursive: true, force: true });
		},
	};
}

let calls = 0;

/** The agent's turn: one codemode script. */
export function script(code: string): AssistantMessage {
	return fauxAssistantMessage([fauxToolCall("codemode", { code }, { id: `script-${++calls}` })], { stopReason: "toolUse" });
}

export const DONE = fauxAssistantMessage([fauxText("done")]);

/** The agent's turn that records the system prompt in effect (base text plus named sections, latest wins), then answers `done`. */
export function doneSeeingSystem(seen: { system?: string }): FauxResponseStep {
	return (request) => {
		const sections: Record<string, string | null> = {};
		const base: string[] = [];
		for (const message of request.messages) {
			if (message.role !== "system") continue;
			base.push(typeof message.content === "string" ? message.content : message.content.map((block) => block.text).join("\n"));
			Object.assign(sections, message.sections ?? {});
		}
		seen.system = [...base, ...Object.values(sections).filter((text): text is string => text !== null)].join("\n");
		return DONE;
	};
}

/** The agent's final turn, recording what the last script printed: the model is the only reader of a tool result. */
export function doneAfter(seen: { output?: string }): FauxResponseStep {
	return (request) => {
		const result = request.messages.findLast((message) => message.role === "toolResult");
		if (result !== undefined && result.role === "toolResult") seen.output = result.content.map((block) => (block.type === "text" ? block.text : "")).join("\n");
		return DONE;
	};
}

/** The extraction model's turn: answer the forced `emit` tool from the text of the item it was shown. */
export function emitFrom(answer: (itemText: string) => JsonObject): FauxResponseStep {
	return (request) => {
		const last = request.messages.at(-1);
		const text = last !== undefined && last.role === "user" && typeof last.content !== "string" ? last.content.map((block) => (block.type === "text" ? block.text : "")).join("\n") : "";
		return fauxAssistantMessage([fauxToolCall("emit", answer(text), { id: `emit-${++calls}` })], { stopReason: "toolUse" });
	};
}

/** Rows a deterministic reader finds in a rendered table: lines `r<n>\t<name>, <instrument>\t\t<fv>\t<cost>`. */
export function readRows(itemText: string): JsonObject {
	const rows = [];
	for (const match of itemText.matchAll(/^r(\d+)\t([^\t\n]+), ([^\t\n,]+)\t[^\t\n]*\t([$\d,. ]+)\t([$\d,. ]+)/gm)) {
		rows.push({ row: Number(match[1]), company_name: match[2]!, instrument_type: match[3]!, fair_value_raw: match[4]!.trim(), total_cost_raw: match[5]!.trim() });
	}
	return { rows };
}
