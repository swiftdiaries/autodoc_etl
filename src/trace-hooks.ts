import type { AssistantMessage, Message, Usage } from "@earendil-works/pi-ai";
import { GenerationTask, hook, type HookRegistration, ToolTask, type ToolRegistration, type ToolTaskInput } from "@earendil-works/pi-durable";
import { failSpan, jobTrace, setTaskSpan, type Span, sizeFields, startSpan, taskSpan, withSpan } from "./telemetry.ts";

/**
 * The agent's own turns and its codemode scripts, from the durable Harness hooks. A turn runs from the request to the
 * last tool result of that round (or to the final answer); the model call and each script are its children.
 */
const textOf = (message: AssistantMessage): string => message.content.flatMap((block) => (block.type === "text" ? [block.text] : [])).join("\n");
const callsOf = (message: AssistantMessage): string[] => message.content.flatMap((block) => (block.type === "toolCall" ? [block.name] : []));

/** Names of the tools the request declares: the leading system message adds them, later ones add or remove more. */
function toolNames(messages: readonly Message[]): string[] {
	const names = new Set<string>();
	for (const message of messages) {
		if (message.role !== "system") continue;
		for (const tool of message.toolsAdded ?? []) names.add(tool.name);
		for (const tool of message.toolsRemoved ?? []) names.delete(tool.name);
	}
	return [...names];
}

export function traceHooks(): HookRegistration[] {
	return [
		hook(GenerationTask, {
			beforeRequest(request, api) {
				const entry = jobTrace(api.conversationId);
				if (entry === undefined) return undefined;
				entry.chat?.end();
				if (entry.turn === undefined) {
					entry.turns++;
					entry.turn = startSpan(`agent turn ${entry.turns}`, "chain", { "autodoc.turn": entry.turns, "autodoc.revision": entry.revision }, entry.job);
					entry.turn.content({ input: request.messages.at(-1) });
				}
				// The system prompt and its tool declarations ride in the request's system messages, so the messages list carries them.
				entry.chat = startSpan("agent model call", "llm", { "autodoc.revision": entry.revision, "autodoc.tools": toolNames(request.messages) }, entry.turn);
				entry.chat.content({ input: request.messages });
				return undefined;
			},
			afterResponse(message, api) {
				const entry = jobTrace(api.conversationId);
				if (entry === undefined) return undefined;
				const chat = entry.chat;
				entry.chat = undefined;
				if (chat !== undefined) {
					chat.setAttributes({ ls_provider: message.provider, ls_model_name: message.responseModel ?? message.model, "autodoc.finish_reason": message.stopReason });
					chat.usage(message.usage);
					chat.content({ output: message.content });
					if (message.stopReason === "error" || message.stopReason === "aborted") failSpan(chat, new Error(message.errorMessage ?? message.stopReason));
					chat.end();
				}
				entry.turn?.content({ output: { text: textOf(message), toolCalls: callsOf(message) } });
				if (!message.content.some((block) => block.type === "toolCall")) {
					entry.turn?.end();
					entry.turn = undefined;
				}
				return undefined;
			},
			afterTools(_assistant, _results, api) {
				const entry = jobTrace(api.conversationId);
				entry?.turn?.end();
				if (entry !== undefined) entry.turn = undefined;
			},
		}),
		hook(ToolTask, {
			beforeTool(call, api) {
				if (call.name !== "codemode" || call.parent !== undefined) return undefined;
				const entry = jobTrace(api.conversationId);
				if (entry === undefined) return undefined;
				// A script still running when the process came back has lost the turn that started it; a stand-in turn keeps the resume visible.
				if (entry.turn === undefined) entry.turn = startSpan(`agent turn ${entry.turns} (resumed)`, "chain", { "autodoc.turn": entry.turns, "autodoc.resumed": true, "autodoc.revision": entry.revision }, entry.job);
				const script = startSpan("codemode script", "tool", { "autodoc.tool": "codemode", ...sizeFields("autodoc.script", call.arguments.code) }, entry.turn);
				script.content({ input: { code: call.arguments.code } });
				setTaskSpan(api.taskId, script);
				return undefined;
			},
			afterTool(call, result, api) {
				const span = taskSpan(api.taskId);
				if (span === undefined || call.name !== "codemode") return undefined;
				setTaskSpan(api.taskId, undefined);
				span.content({ output: result });
				if (result.isError === true) failSpan(span, new Error("codemode script failed"));
				span.end();
				return undefined;
			},
		}),
	];
}

/** Wraps each op so it runs as a tool span under the codemode script that called it, with that span active inside. */
export function traceTools<T extends ToolRegistration>(tools: readonly T[]): T[] {
	return tools.map((tool) => {
		const inner = tool.execute as (args: unknown, api: Parameters<T["execute"]>[1], context: Parameters<T["execute"]>[2]) => ReturnType<T["execute"]>;
		const execute = async (args: unknown, api: Parameters<T["execute"]>[1], context: Parameters<T["execute"]>[2]) => {
			const task = await api.getTask(api.taskId, context);
			const input = task?.input as ToolTaskInput | undefined;
			const parent: Span | undefined = input?.kind === "nested" ? taskSpan(input.parent) : undefined;
			return withSpan(
				`tool ${tool.name}`,
				"tool",
				{ "autodoc.op": tool.name },
				async (span) => {
					span.content({ input: args });
					setTaskSpan(api.taskId, span);
					try {
						const result = await inner(args, api, context);
						const { isError, usage } = result as { isError?: boolean; usage?: Usage };
						span.content({ output: result });
						if (isError === true) failSpan(span, new Error(`${tool.name} returned an error`));
						// Token counts live on the model-call spans; the tool span carries only its summed spend so a backend does not count tokens twice.
						if (usage !== undefined) span.setAttribute("autodoc.usd_cost", usage.cost.total);
						return result;
					} finally {
						setTaskSpan(api.taskId, undefined);
					}
				},
				parent ?? jobTrace(api.conversationId)?.turn,
			);
		};
		return { ...tool, execute } as T;
	});
}
