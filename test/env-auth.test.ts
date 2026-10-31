import { describe, expect, it } from "vitest";
import { autodocEnvAuthContext } from "../src/auth/env.ts";

describe("autodocEnvAuthContext", () => {
	it("serves AUTODOC_ANTHROPIC_API_KEY as ANTHROPIC_API_KEY and hides the generic variables", async () => {
		const auth = autodocEnvAuthContext({ AUTODOC_ANTHROPIC_API_KEY: "sk-autodoc", ANTHROPIC_API_KEY: "sk-global", ANTHROPIC_OAUTH_TOKEN: "sk-ant-oat-global" });
		expect(await auth.env("ANTHROPIC_API_KEY")).toBe("sk-autodoc");
		expect(await auth.env("ANTHROPIC_OAUTH_TOKEN")).toBeUndefined();
		expect(await auth.env("ANTHROPIC_AUTH_TOKEN")).toBeUndefined();
	});

	it("refuses to fall back to a generic key", () => {
		expect(() => autodocEnvAuthContext({ ANTHROPIC_API_KEY: "sk-global" })).toThrow(/AUTODOC_ANTHROPIC_API_KEY/);
	});
});
