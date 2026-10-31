import type { Figure, Money } from "../domain.ts";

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

export type CellKind = "money" | "percent" | "multiple";

const NOT_MEANINGFUL = /^(n\/?a|n\.a\.|nm|n\.m\.)$/i;

/**
 * A fund_positions cell. A value the schedule declines to give ("NM", "N/A") is `null`, not 0, so it cannot pass for a
 * zero; a money dash is 0. Percent is in points ("13.3%" → 13.3, "(5.2)%" → -5.2) and a multiple drops its x.
 * Undefined when the text is not a number at all.
 */
export function parseCell(raw: string, kind: CellKind, unit = 1): Figure | undefined {
	const text = raw.trim();
	if (NOT_MEANINGFUL.test(text)) return { value: null, raw };
	if (kind === "money") return parseMoney(raw, unit);
	if (/^[—–-]+$/.test(text)) return { value: null, raw };
	const negative = /^\(.*\)%?$/.test(text) || text.startsWith("-");
	const digits = text.replace(/[()%x×,\s]|^-/g, "");
	if (!/^\d+(\.\d+)?$/.test(digits)) return undefined;
	return { value: negative ? -Number(digits) : Number(digits), raw };
}
