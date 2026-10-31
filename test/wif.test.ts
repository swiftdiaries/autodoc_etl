import { createServer, type IncomingMessage, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import { mkdtemp, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { tmpdir } from "node:os";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { builtinModels } from "@earendil-works/pi-ai/providers/all";
import { wifAuthContext } from "../src/auth/wif.ts";

interface Seen {
	path: string;
	headers: IncomingMessage["headers"];
	body: string;
}

const JWT_1 = "jwt-one.payload.sig";
const JWT_2 = "jwt-two.payload.sig";

let server: Server;
let baseUrl: string;
let seen: Seen[];
let tokenReply: () => { status: number; body: unknown };
let dir: string;
let tokenFile: string;

beforeEach(async () => {
	seen = [];
	tokenReply = () => ({ status: 200, body: { access_token: "fed-access-1", token_type: "Bearer", expires_in: 3600 } });
	dir = await mkdtemp(join(process.env.TMPDIR ?? tmpdir(), "wif-"));
	tokenFile = join(dir, "token");
	await writeFile(tokenFile, JWT_1);
	server = createServer((req, res) => {
		const chunks: Buffer[] = [];
		req.on("data", (chunk: Buffer) => chunks.push(chunk));
		req.on("end", () => {
			seen.push({ path: req.url ?? "", headers: req.headers, body: Buffer.concat(chunks).toString() });
			res.setHeader("content-type", "application/json");
			if (req.url === "/v1/oauth/token") {
				const reply = tokenReply();
				res.statusCode = reply.status;
				res.end(JSON.stringify(reply.body));
				return;
			}
			res.setHeader("content-type", "text/event-stream");
			const events: [string, unknown][] = [
				["message_start", { type: "message_start", message: { id: "msg_1", type: "message", role: "assistant", model: "m", content: [], stop_reason: null, usage: { input_tokens: 1, output_tokens: 0 } } }],
				["content_block_start", { type: "content_block_start", index: 0, content_block: { type: "text", text: "" } }],
				["content_block_delta", { type: "content_block_delta", index: 0, delta: { type: "text_delta", text: "ok" } }],
				["content_block_stop", { type: "content_block_stop", index: 0 }],
				["message_delta", { type: "message_delta", delta: { stop_reason: "end_turn" }, usage: { output_tokens: 1 } }],
				["message_stop", { type: "message_stop" }],
			];
			res.end(events.map(([name, data]) => `event: ${name}\ndata: ${JSON.stringify(data)}\n\n`).join(""));
		});
	});
	await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
	baseUrl = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
});

afterEach(() => {
	server.close();
});

const wifEnv = (extra: Record<string, string> = {}): Record<string, string> => ({
	ANTHROPIC_FEDERATION_RULE_ID: "fdrl_test",
	ANTHROPIC_ORGANIZATION_ID: "org-uuid",
	ANTHROPIC_IDENTITY_TOKEN_FILE: tokenFile,
	...extra,
});

async function ask(env: Record<string, string | undefined>): Promise<{ text: string; error?: string }> {
	const models = builtinModels({ authContext: wifAuthContext(env) });
	const found = models.getModel("anthropic", "claude-haiku-5-5");
	if (found === undefined) throw new Error("model missing");
	const message = await models.stream({ ...found, baseUrl }, { messages: [{ role: "user", content: "hi", timestamp: Date.now() }] }).result();
	const text = message.content.flatMap((block) => (block.type === "text" ? [block.text] : [])).join("");
	return { text, ...(message.errorMessage === undefined ? {} : { error: message.errorMessage }) };
}

describe("wifAuthContext", () => {
	it("names every missing required variable", () => {
		expect(() => wifAuthContext({ ANTHROPIC_ORGANIZATION_ID: "o" })).toThrow(/ANTHROPIC_FEDERATION_RULE_ID, ANTHROPIC_IDENTITY_TOKEN_FILE/);
	});

	it("points an inline identity token at the file variable", () => {
		expect(() => wifAuthContext({ ANTHROPIC_FEDERATION_RULE_ID: "r", ANTHROPIC_ORGANIZATION_ID: "o", ANTHROPIC_IDENTITY_TOKEN: "jwt" })).toThrow(/ANTHROPIC_IDENTITY_TOKEN is not supported/);
	});

	it("hides API keys so they cannot outrank federation", async () => {
		const ctx = wifAuthContext({ ...wifEnv(), ANTHROPIC_API_KEY: "sk-ant-api03-x", ANTHROPIC_AUTH_TOKEN: "t", ANTHROPIC_OAUTH_TOKEN: "o" });
		expect(await ctx.env("ANTHROPIC_API_KEY")).toBeUndefined();
		expect(await ctx.env("ANTHROPIC_AUTH_TOKEN")).toBeUndefined();
		expect(await ctx.env("ANTHROPIC_OAUTH_TOKEN")).toBeUndefined();
		expect(await ctx.env("ANTHROPIC_FEDERATION_RULE_ID")).toBe("fdrl_test");
	});
});

describe("federation against a fake token endpoint", () => {
	it("exchanges the JWT from the file and serves the access token to the model request", async () => {
		const out = await ask({ ...wifEnv({ ANTHROPIC_SERVICE_ACCOUNT_ID: "svac_1" }), ANTHROPIC_API_KEY: "sk-ant-api03-must-not-be-used" });
		expect(out).toEqual({ text: "ok" });
		const [exchange, request] = seen;
		expect(exchange?.path).toBe("/v1/oauth/token");
		expect(JSON.parse(exchange?.body ?? "{}")).toMatchObject({
			grant_type: "urn:ietf:params:oauth:grant-type:jwt-bearer",
			assertion: JWT_1,
			federation_rule_id: "fdrl_test",
			organization_id: "org-uuid",
			service_account_id: "svac_1",
		});
		expect(request?.headers.authorization).toBe("Bearer fed-access-1");
		expect(request?.headers["x-api-key"]).toBeUndefined();
	});

	it("re-reads the token file when the access token has expired", async () => {
		tokenReply = () => ({ status: 200, body: { access_token: "short-lived", expires_in: 1 } });
		await ask(wifEnv());
		await writeFile(tokenFile, JWT_2);
		tokenReply = () => ({ status: 200, body: { access_token: "fed-access-2", expires_in: 3600 } });
		await ask(wifEnv());
		const exchanges = seen.filter((entry) => entry.path === "/v1/oauth/token");
		expect(exchanges.map((entry) => JSON.parse(entry.body).assertion)).toEqual([JWT_1, JWT_2]);
		const requests = seen.filter((entry) => entry.path !== "/v1/oauth/token");
		expect(requests.at(-1)?.headers.authorization).toBe("Bearer fed-access-2");
	});

	it("surfaces the status and error code of a rejected exchange without the JWT", async () => {
		tokenReply = () => ({ status: 401, body: { error: "invalid_grant", error_description: "no rule matched the assertion" } });
		const out = await ask(wifEnv());
		expect(out.error).toMatch(/401/);
		expect(out.error).toMatch(/invalid_grant/);
		expect(out.error).not.toContain(JWT_1);
	});
});
