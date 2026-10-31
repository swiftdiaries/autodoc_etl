import type { Context } from "@earendil-works/chord/context";
import { createHttpHooks, RealFSProvider, VM } from "@earendil-works/gondolin";
import type { Sandbox, SandboxProvider, SandboxSpec } from "./provider.ts";

const GUEST_WORKSPACE = "/workspace";

/** Rootfs options are passed through to `VM.create`; see sandbox-image/ for the image with python3 and the ops. */
export function gondolinProvider(options: { rootfs?: Parameters<typeof VM.create>[0] extends infer O ? O extends { rootfs?: infer R } ? R : never : never } = {}): SandboxProvider {
	return {
		name: "gondolin",
		async open(spec: SandboxSpec, _context: Context): Promise<Sandbox> {
			const { httpHooks, env } = createHttpHooks({ allowedHosts: spec.allowedHosts });
			const vm = await VM.create({
				httpHooks,
				env,
				rootfs: options.rootfs,
				vfs: { mounts: { [GUEST_WORKSPACE]: new RealFSProvider(spec.hostDir) } },
			});
			return {
				spec,
				exec: async (argv, execOptions, context) => {
					// pseudocode:
					//   proc = vm.exec(argv, { cwd: join(GUEST_WORKSPACE, execOptions.cwd ?? "."), env, stdout: "pipe", stderr: "pipe" })
					//   abort proc on context cancel or execOptions.timeoutMs
					//   rewrite GUEST_WORKSPACE prefixes in stdout/stderr to workspace-relative paths, so the agent
					//   never sees a path no other tool accepts
					void vm;
					void execOptions;
					void context;
					throw new Error(`not implemented: gondolin exec ${argv.join(" ")}`);
				},
				close: () => vm.close(),
			};
		},
	};
}
