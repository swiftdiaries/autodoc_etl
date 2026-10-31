import type { Money } from "../domain.ts";

/**
 * Deterministic: "(1,234)" → -1234, "—" or "-" → 0, "$ 12.5" → 12.5, then times `unit` ("(in thousands)" = 1000).
 * Exposed to scripts as the `parseMoney` global so numbers are never left to the model.
 */
export function parseMoney(raw: string, unit = 1): Money | undefined {
	const text = raw.trim();
	if (/^[—–-]+$/.test(text)) return { value: 0, raw };
	const negative = /^\(.*\)$/.test(text) || text.startsWith("-");
	const digits = text.replace(/[()$,\s€£¥]|^-/g, "");
	if (!/^\d+(\.\d+)?$/.test(digits)) return undefined;
	const value = Math.round(Number(digits) * unit);
	return { value: negative ? -value : value, raw };
}
