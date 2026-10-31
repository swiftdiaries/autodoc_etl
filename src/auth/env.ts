import { type AuthContext, defaultProviderAuthContext } from "@earendil-works/pi-ai";

export const AUTODOC_KEY_VAR = "AUTODOC_ANTHROPIC_API_KEY";

/**
 * Auth context for `--auth env`: the Anthropic key comes from AUTODOC_ANTHROPIC_API_KEY, served to pi-ai as
 * ANTHROPIC_API_KEY. A dedicated name keeps the key out of the generic variable that every other Anthropic-aware tool
 * on the machine picks up. Every other credential variable is hidden, so a global key or token is never billed instead.
 */
export function autodocEnvAuthContext(env: Record<string, string | undefined> = process.env, base: AuthContext = defaultProviderAuthContext()): AuthContext {
	const key = env[AUTODOC_KEY_VAR]?.trim();
	if (!key) throw new Error(`--auth env needs ${AUTODOC_KEY_VAR}`);
	return {
		async env(name) {
			return name === "ANTHROPIC_API_KEY" ? key : undefined;
		},
		fileExists: (path) => base.fileExists(path),
	};
}
