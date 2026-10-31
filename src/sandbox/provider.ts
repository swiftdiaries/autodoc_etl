import type { Context } from "@earendil-works/chord/context";

/** Where doc ops expect their Python inside a guest. A provider without that path rewrites the argv it is given. */
export const GUEST_OPS_DIR = "/opt/autodoc";
export const GUEST_PYTHON = "python3";

/** Durable, JSON-serializable description of a sandbox. Stored in the job doc, so a reopened Harness can rebuild it. */
export type SandboxSpec = {
	provider: string;
	/** Host directory shared with the sandbox. Holds `input.pdf` and `artifacts/`. */
	hostDir: string;
	/** Hosts the sandbox may reach. Empty means no network. */
	allowedHosts: string[];
};

export interface SandboxExecResult {
	exitCode: number;
	stdout: string;
	stderr: string;
}

/**
 * The plugin surface: run a program with the workspace mounted. Files are read and written on the host side of the
 * mount, so a provider never implements a filesystem. Every path an op takes or returns is workspace-relative; the
 * provider alone knows where the workspace sits in the guest.
 */
export interface Sandbox {
	readonly spec: SandboxSpec;
	exec(
		argv: readonly string[],
		options: { cwd?: string; env?: Record<string, string>; timeoutMs?: number },
		context: Context,
	): Promise<SandboxExecResult>;
	close(context: Context): Promise<void>;
}

/** Gondolin, Docker, Firecracker, or a plain directory. `open` must be safe to call again for a spec after a crash. */
export interface SandboxProvider {
	readonly name: string;
	open(spec: SandboxSpec, context: Context): Promise<Sandbox>;
}

export class SandboxRegistry {
	readonly #providers = new Map<string, SandboxProvider>();
	readonly #open = new Map<string, Promise<Sandbox>>();
	readonly #waiting: (() => void)[] = [];
	#live = 0;

	/** After a crash, `resume()` restarts every in-flight job at once; this caps how many VMs boot together. */
	readonly maxOpen: number;

	constructor(maxOpen = 4) {
		this.maxOpen = maxOpen;
	}

	register(provider: SandboxProvider): void {
		this.#providers.set(provider.name, provider);
	}

	/** One live sandbox per host dir, shared across that job's tool calls. A failed open is not cached. */
	resolve(spec: SandboxSpec, context: Context): Promise<Sandbox> {
		let sandbox = this.#open.get(spec.hostDir);
		if (sandbox === undefined) {
			const provider = this.#providers.get(spec.provider);
			if (provider === undefined) throw new Error(`unknown sandbox provider: ${spec.provider}`);
			sandbox = this.#admit().then(() =>
				provider.open(spec, context).catch((error: unknown) => {
					this.#open.delete(spec.hostDir);
					this.#leave();
					throw error;
				}),
			);
			this.#open.set(spec.hostDir, sandbox);
		}
		return sandbox;
	}

	async release(hostDir: string, context: Context): Promise<void> {
		const sandbox = this.#open.get(hostDir);
		if (sandbox === undefined) return;
		this.#open.delete(hostDir);
		try {
			await (await sandbox).close(context);
		} finally {
			this.#leave();
		}
	}

	async closeAll(context: Context): Promise<void> {
		await Promise.allSettled([...this.#open.keys()].map((dir) => this.release(dir, context)));
	}

	async #admit(): Promise<void> {
		if (this.#live >= this.maxOpen) await new Promise<void>((resolve) => this.#waiting.push(resolve));
		this.#live++;
	}

	#leave(): void {
		this.#live--;
		this.#waiting.shift()?.();
	}
}
