import { mkdir, readFile, rename, writeFile } from "node:fs/promises";
import { homedir } from "node:os";
import { dirname, join } from "node:path";
import type { Credential, CredentialInfo, CredentialStore } from "@earendil-works/pi-ai";

export const PI_AUTH_PATH = join(homedir(), ".pi", "agent", "auth.json");

/**
 * pi's auth store (`~/.pi/agent/auth.json`, one type-tagged credential per provider) as a pi-ai CredentialStore, so a
 * Claude Pro/Max login made in pi serves autodoc too. Writes go through a temp file and rename, and `modify` calls
 * are serialized in this process, which is what an OAuth refresh needs. There is no cross-process lock: run one
 * autodoc process against the store at a time.
 */
export function piAuthStore(path: string = PI_AUTH_PATH): CredentialStore {
	type Store = Record<string, Credential>;
	let chain: Promise<unknown> = Promise.resolve();

	async function load(): Promise<Store> {
		try {
			return JSON.parse(await readFile(path, "utf8")) as Store;
		} catch (error) {
			if ((error as NodeJS.ErrnoException).code === "ENOENT") return {};
			throw error;
		}
	}

	async function save(store: Store): Promise<void> {
		await mkdir(dirname(path), { recursive: true });
		const temp = `${path}.${process.pid}.tmp`;
		await writeFile(temp, JSON.stringify(store, null, 2), { mode: 0o600 });
		await rename(temp, path);
	}

	function serialized<T>(fn: () => Promise<T>): Promise<T> {
		const run = chain.then(fn, fn);
		chain = run.catch(() => undefined);
		return run;
	}

	return {
		async read(providerId) {
			return (await load())[providerId];
		},
		async list(): Promise<CredentialInfo[]> {
			return Object.entries(await load()).map(([providerId, credential]) => ({ providerId, type: credential.type }));
		},
		modify(providerId, fn) {
			return serialized(async () => {
				const store = await load();
				const next = await fn(store[providerId]);
				if (next === undefined) return store[providerId];
				store[providerId] = next;
				await save(store);
				return next;
			});
		},
		delete(providerId) {
			return serialized(async () => {
				const store = await load();
				if (!(providerId in store)) return;
				delete store[providerId];
				await save(store);
			});
		},
	};
}
