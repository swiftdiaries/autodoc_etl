import { type AuthContext, defaultProviderAuthContext } from "@earendil-works/pi-ai";

const REQUIRED = ["ANTHROPIC_FEDERATION_RULE_ID", "ANTHROPIC_ORGANIZATION_ID", "ANTHROPIC_IDENTITY_TOKEN_FILE"] as const;
const OPTIONAL = ["ANTHROPIC_SERVICE_ACCOUNT_ID", "ANTHROPIC_WORKSPACE_ID"] as const;

/**
 * Auth context for `--auth wif`: Anthropic workload identity federation and nothing else.
 *
 * pi-ai already runs the federation (the Anthropic SDK's jwt-bearer exchange at /v1/oauth/token, with the token file
 * re-read per exchange and a refresh before expiry), but only as the last fallback after API keys and
 * ANTHROPIC_AUTH_TOKEN. So this fails early on missing config and hides every other credential variable, which makes
 * the mode mean what it says instead of silently billing a key. A custom CredentialStore would be worse: the federated
 * access token is not an `sk-ant-oat` token, so pi-ai would send it as `x-api-key`.
 */
export function wifAuthContext(env: Record<string, string | undefined> = process.env, base: AuthContext = defaultProviderAuthContext()): AuthContext {
	const present = (name: string): string | undefined => (env[name]?.trim() ? env[name] : undefined);
	const missing = REQUIRED.filter((name) => present(name) === undefined);
	if (missing.length > 0) {
		const inline = present("ANTHROPIC_IDENTITY_TOKEN") === undefined ? "" : " (ANTHROPIC_IDENTITY_TOKEN is not supported; write the JWT to a file and point ANTHROPIC_IDENTITY_TOKEN_FILE at it)";
		throw new Error(`--auth wif needs ${missing.join(", ")}${inline}; ANTHROPIC_WORKSPACE_ID is also needed when the federation rule spans several workspaces`);
	}
	const allowed = new Set<string>([...REQUIRED, ...OPTIONAL]);
	return {
		async env(name) {
			return allowed.has(name) ? present(name) : undefined;
		},
		fileExists: (path) => base.fileExists(path),
	};
}
