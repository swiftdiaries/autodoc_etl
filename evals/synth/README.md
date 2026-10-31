# Synthetic private-fund statement corpus

Fictitious US GAAP (ASC 946) investment-company financial statements, rendered in many house styles, each with exact
ground truth. Purpose: score autodoc_etl on long-tail layouts. Every auditor, fund, GP and company is invented, and
every page carries the footer `SYNTHETIC TEST DOCUMENT`. No real firm names, logos or text are used.
(kpmg.com was unreachable from the build sandbox, so the section structure follows the usual illustrative
investment-company statement layout from memory; nothing was copied.)

## Regenerate

    uv run generate.py --out corpus/ --seed 0      # writes corpus/<doc_id>.pdf and gt/<doc_id>.json (sibling of corpus/)
    uv run verify.py --corpus corpus/ --gt gt/     # raw cells printed on the right page, units parse, scans have no text
    python3 score.py --gt gt/ --pred predictions/ --out report.json

Generation is deterministic from the seed (text PDFs and GT are byte-identical across runs; scanned PDFs use
seeded noise but pymupdf may stamp ids, so scanned bytes can differ between runs while the pixels are identical).
The `dense_cn` docs (below) live in `dense_cn.py`, are appended after the original 24 and draw from their own seeded
RNG streams, so adding them did not change any original text PDF or GT file. Ground truth is emitted from the same data model that renders the PDF.

## Ground truth: gt/<doc_id>.json

    { "holdings":   { "holdings": Holding[], "totals": Totals },   // exactly HoldingsResult in src/domain.ts
      "fund_attrs": { fund_name, general_partner, audit_firm, accounting_method, fund_type, period_end,
                      total_partners_capital, total_investments_fair_value, geography, fund_status, valuation_logic },
      "meta":       { dimensions, seed, units, visible_fields, expected_row_count, soi_page_count, text_layer, ... } }

- `Holding.total_cost` / `fair_value` are `{value, raw}`: `value` is whole dollars after unit scaling, `raw` is the cell
  text as printed ("(1,234)", "—", "12.4"). `source` is `{page}` only, 1-based physical page. The generator cannot know
  autodoc's `table:<page>:<index>` refs, so `table` and `row` are omitted and the scorer checks page only.
- `sector` / `geography` appear on a holding only when the document shows them (`meta.visible_fields`).
- `Totals`: `soiPages`, SOI grand total cost and fair value, and total partners' capital from the statement of assets
  and liabilities, all with printed `raw`. `meta.expected_row_count` is the row count for completeness checks.
- `meta` also keeps statement figures, SOI sector subtotals, FX table and per-holding fair-value levels.
- Consistency is asserted at build time: rows sum to subtotals and the SOI total, the fair-value hierarchy table ties to
  total investments, statement of assets and liabilities, operations, partners' capital and cash flows all reconcile.

## Predictions and score.py

`predictions/<doc_id>.holdings.json` is the `result` committed by `emit_result` for target `holdings`.
Optional `<doc_id>.fund_attrs.json` and `<doc_id>.run.json` (`{usd_cost, latency_ms, turns, scripts}`).
A doc with no holdings prediction scores zero on every row metric.

Per doc and aggregated, then broken down by style, hierarchy, numfmt, length, fund_type, extras, currency, scanned, edge
(`currency` is `meta.dimensions.currency` when present, else `mixed` for the multicurrency extras and `single`):

- precision / recall / f1 on exact `(company_name, instrument_type, fair_value.value)` multiset matches (names are
  normalised: case, punctuation, footnote markers like "(2)" and currency tags like "[EUR]" are ignored).
- field accuracy over paired rows (leftover rows pair by name+instrument, nearest fair value): name, instrument, and
  sector/geography when visible.
- provenance accuracy: `source.page` equals GT page, over paired rows.
- numeric exactness (`value`) and raw exactness (`raw`, ignoring `$` and spaces), reported separately, plus a count of
  scale (x1000, x1e6) or sign errors.
- completeness: `1 - |pred_rows/expected_rows - 1|`, so emitting fewer rows (or padding) scores badly even if math checks.
- totals: `soiPages` set equality, grand total cost/FV and partners' capital exactly equal, plus whether predicted rows
  sum to the printed total and to the true total (`reconciled` = FV total correct and rows sum to it).
- `zh_name_accuracy`: over paired rows whose GT has `company_name_zh`, exact match after dropping whitespace and
  parentheses. Reported only (not part of P/R/F1 or field accuracy). `currency_accuracy` likewise for the optional
  per-holding `currency`. Both are `-` for docs without those fields.
- fund_attrs accuracy (numbers compared numerically, text normalised), and mean run cost, latency, turns, scripts.

## Variation dimensions

Dimension tuples are chosen by greedy all-pairs coverage (best of 12 restarts), not the cross product.

| dimension | values |
|---|---|
| style | dense_cn (see below), classic_serif (Times, centred header, rules, letter portrait), modern_sans (Helvetica, left header, zebra, A4, fair value before cost, single-instrument companies merged onto one line, "Page n of N"), wide_typewriter (Courier, landscape SOI, dotted leaders, shares/principal column, % in sector heading), boxed_grid (Helvetica, banded header, full grid, landscape SOI, fair value before cost) |
| hierarchy | geo_sector (geography, sector with % of capital, company, instrument), sector, flat ("Company, Instrument" per row), asset_class (equity / debt / warrants / investee funds) |
| numfmt | dollars_plain ($ on every cell, zeros as 0), dollars_first ($ on first row per page and totals, dash zeros), thousands, millions (one decimal) |
| length | short (1 SOI page), medium (2-4), long (6+), with "(continued)" headings repeating geography / sector / company, and a company's instruments splitting across pages |
| fund_type | buyout, venture, credit (credit facility, interest expense), fof (investee funds, NAV practical expedient) |
| extras | none, multicurrency (EUR/GBP/CAD holdings tagged `[EUR]`, FX note), footnotes (markers on names and instruments, legend after the total) |
| currency | single, mixed (`dense_cn` only is set explicitly; the original docs derive it from extras) |
| scanned | rasterised at 150 dpi, skewed 0.6-1.6 degrees, speckle noise, JPEG, no text layer (4 docs; the 2 dense_cn scans use 175 dpi) |

Every statement also exercises parentheses negatives, `$` placement, dash zeros (zero cost warrants, written-off holdings),
"(in thousands)" style unit headers (phrasing differs per style), and the other statements (auditors' report, assets
and liabilities, operations, partners' capital, cash flows, notes with Level 1/2/3 table, commitments, highlights).
Rows are never cut mid-row at a page break; the split is between rows inside a company group.

## dense_cn: Chinese PE evergreen-fund holdings schedule

A 5th house style (`dense_cn.py`, outside the pairwise dimension grid; its tuples are fixed). Landscape A4, 6.2pt body,
8.1pt rows (about 55 rows per page), 12 columns (13 when mixed currency): No., investee name (English), investee name
(Chinese, own column), industry or city/province, instrument, date of first investment, % equity, cost, fair value,
unrealised gain/(loss), % of net assets, valuation method / fair value level, and `Ccy` on mixed docs. Header cells carry
English and Chinese labels. Thin or no rules, optional zebra shading or hairline row rules. Amounts in `RMB'000`
(`人民币千元`, x1000) or `RMB 10,000` (`人民币万元`, x10000, two decimals). Parenthesised negatives, `-` for zero.
Groups with subtotals and a grand total: by industry (`hierarchy=industry`) or by status (`hierarchy=listing_status`:
Unlisted equity investments, Listed equity investments (lock-up), Fund investments). Page 1 is a short statement of net
assets with a bilingual basis of preparation (and the FX note on mixed docs), the SOI follows from page 2, and the last
page is the fair value hierarchy table.

Chinese text uses reportlab's built-in `STSong-Light` CID font, so no font download is needed. Text-layer docs extract
the Chinese names with PyMuPDF. Scanned docs are rasterised at 175 dpi (150 dpi for the older styles) with the same
seeded skew, noise, blur and JPEG as the other scans; the 6.2pt print is barely legible at that resolution on purpose.

GT additions (all optional beyond `HoldingsResult`): per holding `company_name_zh`, `unrealized_gain_loss` (already in
the schema), and on mixed docs `currency` (`USD` for USD-denominated holdings, `CNY` otherwise). Money `value` is whole
RMB after unit scaling for every row, including USD holdings, because the schedule prints them translated at the FX-note
rate. `meta.currency` is `CNY`, `meta.units_label_zh`, `meta.fx` (`{USD: {rate, rmb, local}}`),
`meta.soi_group_subtotals`, `meta.soi_columns`, `meta.scan_dpi` are new. `instrument_type` is printed in its own column
(Ordinary shares, Preferred shares, Convertible bonds, Listed shares, LP interest). `geography` is the printed
city/province and only appears on `industry` docs; `sector` is the industry. `totalPartnersCapital` is the net assets
figure on page 1.

| doc_id | hierarchy | numfmt | length | extras | currency | scanned | pages (SOI) | rows |
|---|---|---|---|---|---|---|---|---|
| cn-01-text-short-industry | industry | rmb_thousands | short | none | single | False | 5 (3) | 100 |
| cn-02-text-long-listing-wan | listing_status | rmb_wan | long | none | single | False | 8 (6) | 310 |
| cn-03-text-long-industry-mixed | industry | rmb_thousands | long | multicurrency | mixed | False | 8 (6) | 310 |
| cn-04-scan-short-industry-mixed | industry | rmb_thousands | short | multicurrency | mixed | True | 5 (3) | 100 |
| cn-05-scan-long-listing | listing_status | rmb_thousands | long | none | single | True | 8 (6) | 310 |

All five have style `dense_cn` and fund_type `evergreen`.

## Edge cases (hard on purpose)

- `edge-1-scanned-fof-multicurrency`: heavy skew (up to about 3 degrees) and noise on a landscape fund-of-funds SOI with
  geography/sector/company/instrument continuation headers, `[EUR]`-style tags and footnote markers on names.
- `edge-2-negatives-wrapped-flat`: flat list where company and instrument share one string, names wrapping to 2-3 lines,
  negative derivative fair values in parentheses, dash zeros, "(in millions)" with one decimal, dotted leaders, a
  mixed shares/principal column, 7 SOI pages, fund status "in wind-down".
- `edge-3-dense-duplicates`: a single crammed small-type SOI page; the same company and instrument appear in several
  geography blocks with different amounts, so identity needs context. (The scorer's multiset matching handles it, but a
  pipeline that dedupes on name+instrument will lose rows.)

## Corpus (seed 0)

| doc_id | style | hierarchy | numfmt | length | fund_type | extras | scanned | pages (SOI) | rows |
|---|---|---|---|---|---|---|---|---|---|
| edge-1-scanned-fof-multicurrency | boxed_grid | geo_sector | thousands | medium | fof | multicurrency | True | 11 (4) | 55 |
| edge-2-negatives-wrapped-flat | wide_typewriter | flat | millions | long | credit | none | False | 15 (8) | 153 |
| edge-3-dense-duplicates | modern_sans | geo_sector | dollars_first | short | venture | footnotes | False | 8 (1) | 24 |
| synth-01-boxed-fof-asset_class | boxed_grid | asset_class | millions | long | fof | none | False | 13 (6) | 175 |
| synth-02-boxed-venture-flat | boxed_grid | flat | dollars_plain | long | venture | none | False | 13 (6) | 238 |
| synth-03-boxed-credit-flat | boxed_grid | flat | thousands | short | credit | multicurrency | True | 8 (1) | 12 |
| synth-04-boxed-fof-geo_sector | boxed_grid | geo_sector | dollars_plain | medium | fof | multicurrency | False | 10 (3) | 55 |
| synth-05-boxed-buyout-geo_sector | boxed_grid | geo_sector | millions | medium | buyout | multicurrency | False | 11 (4) | 55 |
| synth-06-boxed-credit-sector | boxed_grid | sector | dollars_first | medium | credit | footnotes | False | 10 (3) | 55 |
| synth-07-classic-credit-asset_class | classic_serif | asset_class | dollars_plain | medium | credit | footnotes | True | 10 (3) | 55 |
| synth-08-classic-buyout-flat | classic_serif | flat | dollars_first | medium | buyout | multicurrency | False | 9 (2) | 55 |
| synth-09-classic-buyout-geo_sector | classic_serif | geo_sector | dollars_first | long | buyout | footnotes | False | 14 (7) | 150 |
| synth-10-classic-venture-sector | classic_serif | sector | millions | short | venture | multicurrency | False | 8 (1) | 12 |
| synth-11-classic-fof-sector | classic_serif | sector | thousands | long | fof | none | False | 13 (6) | 150 |
| synth-12-modern-buyout-asset_class | modern_sans | asset_class | thousands | medium | buyout | none | True | 9 (2) | 55 |
| synth-13-modern-buyout-flat | modern_sans | flat | millions | medium | buyout | multicurrency | False | 9 (2) | 64 |
| synth-14-modern-credit-geo_sector | modern_sans | geo_sector | dollars_plain | short | credit | none | False | 8 (1) | 12 |
| synth-15-modern-venture-geo_sector | modern_sans | geo_sector | millions | long | venture | footnotes | False | 13 (6) | 175 |
| synth-16-modern-fof-sector | modern_sans | sector | dollars_first | short | fof | footnotes | False | 8 (1) | 12 |
| synth-17-wide-venture-asset_class | wide_typewriter | asset_class | dollars_first | short | venture | none | False | 8 (1) | 12 |
| synth-18-wide-credit-asset_class | wide_typewriter | asset_class | millions | long | credit | multicurrency | False | 14 (7) | 150 |
| synth-19-wide-fof-flat | wide_typewriter | flat | thousands | short | fof | footnotes | False | 8 (1) | 12 |
| synth-20-wide-venture-geo_sector | wide_typewriter | geo_sector | thousands | medium | venture | footnotes | False | 11 (4) | 55 |
| synth-21-wide-buyout-sector | wide_typewriter | sector | dollars_plain | short | buyout | footnotes | False | 8 (1) | 12 |

## verify.py

Checks every doc: page count; text-layer docs print every GT `raw` cell on its GT page (word tokens first, then a
regex over the page text so cells fused with adjacent CJK text still count), no banned real firm names, footer present,
raw parses to the value under the doc's units, rows sum to the grand total cost and fair value, and
`unrealized_gain_loss == fair_value - total_cost`. Scanned docs must have no text layer and an image on every page.
`dense_cn` docs additionally need the English and Chinese names on the GT page, the net assets total on page 1, and group
subtotals that sum to the grand total.

## Known limits

Page numbers are physical 1-based indices. Realized amounts use a simplified fund (no prior-year comparatives, no
schedule of derivatives apart from edge-2). `shares_or_principal` is rendered but not in GT. The scorer's name matching
is exact after normalisation, so abbreviations ("Inc." vs "Incorporated") count as misses.

## Running autodoc over the corpus

    node scripts/run-eval.ts --docs synth-01 [--auth env|pi|wif]

`--auth env` (default) uses `AUTODOC_ANTHROPIC_API_KEY` and ignores the generic `ANTHROPIC_*` variables, `pi` uses pi's login, and `wif` uses
Anthropic workload identity federation: set `ANTHROPIC_FEDERATION_RULE_ID`, `ANTHROPIC_ORGANIZATION_ID`,
`ANTHROPIC_IDENTITY_TOKEN_FILE` (a file holding the issuer's JWT, re-read on each exchange), and optionally
`ANTHROPIC_SERVICE_ACCOUNT_ID` and `ANTHROPIC_WORKSPACE_ID` (needed when the rule spans several workspaces).
