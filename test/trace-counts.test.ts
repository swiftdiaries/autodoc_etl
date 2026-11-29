import { describe, expect, it } from "vitest";
import { traceCounts } from "../src/ops/workspace.ts";

describe("traceCounts", () => {
	it("counts a paid call on an item already paid for as a reread, and never counts cache hits as paid", () => {
		const rows = [
			{ item: "table:4:0", cached: false },
			{ item: "table:9:0", cached: false },
			{ item: "table:4:0", cached: true },
			{ item: "table:4:0", cached: false },
			{ item: { a: 1 }, cached: false },
			{ item: { a: 1 }, cached: false },
		];
		expect(traceCounts(rows)).toEqual({ paidCalls: 5, cacheHits: 1, rereads: 2 });
	});

	it("is zero for an empty trace", () => {
		expect(traceCounts([])).toEqual({ paidCalls: 0, cacheHits: 0, rereads: 0 });
	});
});
