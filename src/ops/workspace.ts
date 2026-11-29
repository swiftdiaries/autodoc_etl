import { appendFile, mkdir, readFile, writeFile } from "node:fs/promises";
import { join } from "node:path";
import type { JsonValue } from "@earendil-works/chord";
import type { ImageContent } from "@earendil-works/pi-ai";
import type { DocProfile, Ref } from "../domain.ts";

export type ParsedRef =
	| { kind: "page"; page: number }
	| { kind: "table"; page: number; index: number }
	| { kind: "image"; page: number };

const REF = /^(page|table|image):(\d+)(?::(\d+))?$/;

export function parseRef(value: unknown): ParsedRef | undefined {
	if (typeof value !== "string") return undefined;
	const match = REF.exec(value);
	if (match === null) return undefined;
	const page = Number(match[2]);
	if (match[1] === "table") return match[3] === undefined ? undefined : { kind: "table", page, index: Number(match[3]) };
	if (match[3] !== undefined) return undefined;
	return { kind: match[1] as "page" | "image", page };
}

export interface TraceCounts {
	paidCalls: number;
	cacheHits: number;
	/** Paid calls whose item an earlier paid call in the same trace already read. */
	rereads: number;
}

/** Model calls from one job's trace.jsonl rows, in order. A reread is money spent on an item that was already paid for. */
export function traceCounts(rows: readonly { item: unknown; cached: boolean }[]): TraceCounts {
	const paid = new Set<string>();
	const counts: TraceCounts = { paidCalls: 0, cacheHits: 0, rereads: 0 };
	for (const { item, cached } of rows) {
		if (cached) {
			counts.cacheHits++;
			continue;
		}
		counts.paidCalls++;
		const key = JSON.stringify(item);
		if (paid.has(key)) counts.rereads++;
		paid.add(key);
	}
	return counts;
}

export function isRef(value: unknown): value is Ref {
	return parseRef(value) !== undefined;
}

export interface TableArtifact {
	ref: Ref;
	page: number;
	rows: string[][];
}

/** Rows numbered so a model can cite `row` in its provenance and a script can index back into the table. */
export function renderTable(table: TableArtifact): string {
	return table.rows.map((row, index) => `r${index}\t${row.join("\t")}`).join("\n");
}

/**
 * The host side of a job's mount. Doc ops write here through the sandbox; everything else (LLM ops, peek, validate,
 * the trace) reads and writes here directly, so refs resolve without a VM round trip.
 */
export class Workspace {
	readonly hostDir: string;

	constructor(hostDir: string) {
		this.hostDir = hostDir;
	}

	artifact(name: string): string {
		return join(this.hostDir, "artifacts", name);
	}

	async pageText(page: number): Promise<string> {
		return readFile(this.artifact(`page-${page}.txt`), "utf8");
	}

	async table(page: number, index: number): Promise<TableArtifact> {
		return JSON.parse(await readFile(this.artifact(`table-${page}-${index}.json`), "utf8")) as TableArtifact;
	}

	async image(page: number): Promise<ImageContent> {
		return { type: "image", data: (await readFile(this.artifact(`image-${page}.png`))).toString("base64"), mimeType: "image/png" };
	}

	async profile(): Promise<DocProfile | undefined> {
		try {
			return JSON.parse(await readFile(this.artifact("profile.json"), "utf8")) as DocProfile;
		} catch {
			return undefined;
		}
	}

	/** What a prompt gets for a ref: text for pages and tables, an image block for renders. */
	async content(ref: ParsedRef): Promise<string | ImageContent> {
		switch (ref.kind) {
			case "page":
				return this.pageText(ref.page);
			case "table":
				return renderTable(await this.table(ref.page, ref.index));
			case "image":
				return this.image(ref.page);
		}
	}

	/** What Python gets for a ref: text, the rows, or the image's workspace-relative path. */
	async value(ref: ParsedRef): Promise<JsonValue> {
		switch (ref.kind) {
			case "page":
				return this.pageText(ref.page);
			case "table":
				return (await this.table(ref.page, ref.index)).rows;
			case "image":
				return `artifacts/image-${ref.page}.png`;
		}
	}

	async writeArtifact(name: string, value: JsonValue): Promise<string> {
		await mkdir(this.artifact(""), { recursive: true });
		await writeFile(this.artifact(name), JSON.stringify(value));
		return `artifacts/${name}`;
	}

	async appendTrace(record: object): Promise<void> {
		await mkdir(this.artifact(""), { recursive: true });
		await appendFile(this.artifact("trace.jsonl"), `${JSON.stringify(record)}\n`);
	}
}
