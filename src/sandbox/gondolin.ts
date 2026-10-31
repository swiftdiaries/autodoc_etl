import { join } from "node:path";
import type { Context } from "@earendil-works/chord/context";
import { createHttpHooks, RealFSProvider, VM } from "@earendil-works/gondolin";
import { GUEST_PYTHON, type Sandbox, type SandboxProvider, type SandboxSpec } from "./provider.ts";

const GUEST_WORKSPACE = "/workspace";
const GUEST_PYTHON_PATH = "/usr/bin/python3";

export interface GondolinOptions {
	/** Image ref (`autodoc:latest`), build id, or directory with the kernel, initramfs and rootfs; see sandbox-image/. */
	imagePath?: string;
	vmm?: "qemu" | "krun";
	memory?: string;
	cpus?: number;
	/** Default `cow`, which writes a qcow2 overlay under /tmp; `readonly` needs no overlay, and the ops only write to the mount. */
	rootfsMode?: "readonly" | "memory" | "cow";
}

/** Guest paths never reach the agent: every path an op takes or returns is workspace-relative. */
function hostRelative(text: string): string {
	return text.replaceAll(`${GUEST_WORKSPACE}/`, "");
}

function guestArgv(argv: readonly string[]): string[] {
	const [file, ...rest] = argv;
	return [file === GUEST_PYTHON ? GUEST_PYTHON_PATH : file!, ...rest];
}

export function gondolinProvider(options: GondolinOptions = {}): SandboxProvider {
	return {
		name: "gondolin",
		async open(spec: SandboxSpec, _context: Context): Promise<Sandbox> {
			const { httpHooks, env } = createHttpHooks({ allowedHosts: spec.allowedHosts });
			const vm = await VM.create({
				httpHooks,
				env,
				sandbox: {
					...(options.imagePath === undefined ? {} : { imagePath: options.imagePath }),
					...(options.vmm === undefined ? {} : { vmm: options.vmm }),
					netEnabled: spec.allowedHosts.length > 0,
				},
				...(options.memory === undefined ? {} : { memory: options.memory }),
				...(options.cpus === undefined ? {} : { cpus: options.cpus }),
				...(options.rootfsMode === undefined ? {} : { rootfs: { mode: options.rootfsMode } }),
				vfs: { mounts: { [GUEST_WORKSPACE]: new RealFSProvider(spec.hostDir) } },
			});
			return {
				spec,
				exec: async (argv, execOptions, context) => {
					const signals = [context.abortSignal, execOptions.timeoutMs === undefined ? undefined : AbortSignal.timeout(execOptions.timeoutMs)].filter((signal): signal is AbortSignal => signal !== undefined);
					const result = await vm.exec(guestArgv(argv), {
						cwd: join(GUEST_WORKSPACE, execOptions.cwd ?? "."),
						...(execOptions.env === undefined ? {} : { env: execOptions.env }),
						...(signals.length === 0 ? {} : { signal: AbortSignal.any(signals) }),
					});
					return { exitCode: result.exitCode, stdout: hostRelative(result.stdout), stderr: hostRelative(result.stderr) };
				},
				close: () => vm.close(),
			};
		},
	};
}
