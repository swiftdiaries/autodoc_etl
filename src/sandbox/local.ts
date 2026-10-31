import { execFile } from "node:child_process";
import { join } from "node:path";
import type { SandboxProvider } from "./provider.ts";

/** No isolation. For tests and for developing ops on the host before the Gondolin image exists. */
export const localProvider: SandboxProvider = {
	name: "local",
	async open(spec) {
		return {
			spec,
			exec: (argv, options, context) =>
				new Promise((resolve) => {
					const [file, ...args] = argv;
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
