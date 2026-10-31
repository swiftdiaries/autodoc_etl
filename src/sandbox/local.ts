import { execFile } from "node:child_process";
import { basename, join } from "node:path";
import { fileURLToPath } from "node:url";
import { GUEST_OPS_DIR, GUEST_PYTHON, type SandboxProvider } from "./provider.ts";

const OPS_DIR = fileURLToPath(new URL("../../sandbox-image/ops/", import.meta.url));

/** `python3 /opt/autodoc/<op>.py` becomes `uv run --script sandbox-image/ops/<op>.py`, so the host needs no installs. */
function hostArgv(argv: readonly string[]): string[] {
	const [file, script, ...rest] = argv;
	if (file === GUEST_PYTHON && script?.startsWith(`${GUEST_OPS_DIR}/`)) {
		return ["uv", "run", "--quiet", "--script", join(OPS_DIR, basename(script)), ...rest];
	}
	return [...argv];
}

/** No isolation. For tests and for developing ops on the host before the Gondolin image exists. */
export const localProvider: SandboxProvider = {
	name: "local",
	async open(spec) {
		return {
			spec,
			exec: (argv, options, context) =>
				new Promise((resolve) => {
					const [file, ...args] = hostArgv(argv);
					execFile(
						file!,
						args,
						{ cwd: join(spec.hostDir, options.cwd ?? "."), env: { ...process.env, ...options.env }, timeout: options.timeoutMs, signal: context.abortSignal, maxBuffer: 64 * 1024 * 1024 },
						(error, stdout, stderr) =>
							resolve({ exitCode: error === null ? 0 : typeof error.code === "number" ? error.code : 1, stdout, stderr }),
					);
				}),
			close: async () => {},
		};
	},
};
