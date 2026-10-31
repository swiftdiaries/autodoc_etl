import { readdir } from "node:fs/promises";
import { fauxAssistantMessage, fauxText, type FauxResponseStep } from "@earendil-works/pi-ai";
import { afterEach, describe, expect, it } from "vitest";
import { jobDirName } from "../src/harness.ts";
import { context, doneSeeingSystem, openTestAutodoc, SYNTH_01, type TestAutodoc } from "./support.ts";

let app: TestAutodoc;
afterEach(async () => {
	await app?.close();
});

const PDF = { pdfPath: SYNTH_01, target: "holdings" } as const;

function doneSeeingKickoff(seen: { kickoff?: string }): FauxResponseStep {
	return (request) => {
		const first = request.messages.find((message) => message.role === "user");
		seen.kickoff = first === undefined ? "" : typeof first.content === "string" ? first.content : first.content.map((block) => (block.type === "text" ? block.text : "")).join("\n");
		return fauxAssistantMessage([fauxText("done")]);
	};
}

describe("fund and lookThrough on a job", () => {
	it("reach the kickoff message and the system prompt", async () => {
		app = await openTestAutodoc({ maxRevisions: 0 });
		const feeder: { system?: string; kickoff?: string } = {};
		app.faux.setResponses([doneSeeingSystem(feeder)]);
		const one = await app.app.submit({ ...PDF, requestId: "feeder", fund: "  Silverdale Access Feeder Fund, L.P. ", lookThrough: true }, context);
		await expect(one.wait(context)).rejects.toThrow(/no accepted result/);
		expect(feeder.system).toContain('only the fund named "Silverdale Access Feeder Fund, L.P."');
		expect(feeder.system).toContain("Look through the feeder's investment in its master fund");

		const own: { system?: string; kickoff?: string } = {};
		app.faux.setResponses([doneSeeingKickoff(own)]);
		const two = await app.app.submit({ ...PDF, requestId: "own", fund: "Ottercombe Feeder" }, context);
		await expect(two.wait(context)).rejects.toThrow(/no accepted result/);
		expect(own.kickoff).toContain('only the fund named "Ottercombe Feeder"');
		expect(own.kickoff).toContain("including a single line for an investment in a master fund");
		expect(own.kickoff).not.toContain("Look through");

		const plain: { kickoff?: string } = {};
		app.faux.setResponses([doneSeeingKickoff(plain)]);
		await expect((await app.app.submit({ ...PDF, requestId: "plain" }, context)).wait(context)).rejects.toThrow(/no accepted result/);
		expect(plain.kickoff).toMatch(/^Extract the `holdings` target from input\.pdf\. Work only through/);
	}, 60_000);

	it("make two funds of one PDF and requestId two jobs, and leave a fundless job's identity unchanged", async () => {
		app = await openTestAutodoc({ maxRevisions: 0 });
		app.faux.setResponses(Array.from({ length: 5 }, () => fauxAssistantMessage([fauxText("done")])));
		const a = await app.app.submit({ ...PDF, requestId: "r", fund: "A" }, context);
		const b = await app.app.submit({ ...PDF, requestId: "r", fund: "B" }, context);
		const bare = await app.app.submit({ ...PDF, requestId: "r" }, context);
		const falsy = await app.app.submit({ ...PDF, requestId: "r", lookThrough: false, fund: "  " }, context);
		await Promise.allSettled([a.wait(context), b.wait(context), bare.wait(context)]);

		expect(a.conversationId).not.toBe(b.conversationId);
		expect(falsy.conversationId).toBe(bare.conversationId);
		expect((await app.app.submit({ ...PDF, requestId: "r", fund: "A" }, context)).conversationId).toBe(a.conversationId);

		const lookThrough = await app.app.submit({ ...PDF, requestId: "r", fund: "A", lookThrough: true }, context);
		expect(lookThrough.conversationId).not.toBe(a.conversationId);

		const dirs = await readdir(app.workRoot);
		expect(dirs).toContain(jobDirName("default", "r"));
		expect(dirs).toContain(jobDirName("default", "r", { fund: "A" }));
		expect(dirs).toContain(jobDirName("default", "r", { fund: "B" }));
		expect(dirs).toContain(jobDirName("default", "r", { fund: "A", lookThrough: true }));
		expect(new Set(dirs).size).toBe(4);
		await Promise.allSettled([lookThrough.wait(context)]);
	}, 60_000);
});
