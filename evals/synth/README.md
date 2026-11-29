# Synthetic private-fund statement corpus

Fictitious private-fund reporting with exact ground truth: US GAAP (ASC 946) and IFRS investment-company statements in
many house styles, plus layouts modelled on real private-equity reporting (pension-plan LP schedules, listed-trust
portfolio pages, audit-firm condensed schedules, prose reviews). Purpose: score autodoc_etl on long-tail layouts. Every auditor, fund, GP and company is invented, and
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
RNG streams, so adding them did not change any original text PDF or GT file. The realistic families (below) follow the
same rule: their specs come after every earlier spec and seed their own streams, so the original 29 GT files and 23 text
PDFs stayed byte-identical when they were added. Ground truth is emitted from the same data model that renders the PDF.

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

- `meta.task` (realistic families only) is the job request: `{target, fund?, look_through?}`. A GT file without it is a
  `holdings` job on the whole document. `run-eval` passes it through as `target`, `fund`, `lookThrough`.

## Predictions and score.py

`predictions/<doc_id>.<target>.json` is the `result` committed by `emit_result` for the doc's `meta.task.target`
(`holdings` unless the GT says otherwise).
Optional `<doc_id>.fund_attrs.json` and `<doc_id>.run.json` (`{usd_cost, latency_ms, turns, scripts}`).
A doc with no holdings prediction scores zero on every row metric.

Per doc and aggregated, then broken down by family, style, hierarchy, numfmt, length, fund_type, extras, currency,
scanned, edge, accounting, gains, multi_fund, target. `currency` is `mixed` for dense_cn mixed docs and the
multicurrency extras, else `single`. Docs older than the realistic families default to family `statement` (`dense_cn`
for those), accounting `us_gaap` (`prc_cas`), gains `unrealized`, multi_fund `single`, target `holdings`.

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
- `realized_accuracy`: over paired rows whose GT has `realized_gain_loss`, exact value. Reported only.
- fund_attrs accuracy (numbers compared numerically, text normalised), and mean run cost, latency, turns, scripts.
- `fund_positions` docs: rows match as a multiset on (normalised fund name, commitment value), leftovers pair by name.
  Field accuracy covers every field the GT row prints (asset class, vintage, commitment date, the five amounts, net IRR,
  MOIC); a not-meaningful GT cell (`value: null`) matches only a null. numeric/raw exactness cover the five amounts.
  Totals: each printed total equal, `schedulePages` set equality, and whether the rows sum to the true NAV total
  (commitment total on performance tables); `reconciled` needs both.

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

## Realistic families (pe_common.py, lp_schedule.py, trust_portfolio.py, audited.py)

Modelled on the layout of public private-equity reporting (pension board packets, a listed fund-of-funds trust's
annual report, an audit firm's illustrative condensed schedule). Layout only: every name, number and sentence is
invented, and verify.py bans the names visible in those reference pages. All 25 docs carry `meta.dimensions.family`,
`accounting`, `gains`, `multi_fund` and `target`.

- `lp_schedule` (target `fund_positions`): an LP's private-markets summary exported from a spreadsheet. One row per
  fund commitment: fund name, asset class code (PE/RE/IN/AC/NR), commitment, date of commitment (M/D/YYYY), amount
  contributed, total distributions, current market value, total value (C+D), interim net IRR. Variants: boxed title,
  light-blue zebra rows, `$` in its own column, multi-row headers with formula letters ("Commitment (A)", "Total Value
  (C+D)"), units only in the page footer ("(all dollar amounts in thousands)") or under the title, hairline rules,
  asset-class groups with subtotals, a TVPI column, continuation pages without repeated headers, and packets where a
  cover memo and a trailing-period performance table (vintage, QTD/YTD/1/3/5/10-year IRR, `N/A`) sit beside the
  target summary, before or after it. `lp-04` makes the performance table itself the target (fund name, vintage,
  commitment in whole dollars, inception IRR as `net_irr`).
- `trust_portfolio` (target `holdings`): dense, rule-free "Portfolio Holdings" pages (about 70 rows a page at 5.3pt),
  grouped by strategy and region with bold coloured group totals and a hairline above each, a geographic focus column,
  valuation in GBP'000 or EUR'000 and % of total portfolio (`-` below 0.05%), a two-tone title, a running header, and
  a side-tab navigation strip on the page edge. The last page is an IFRS statement of financial position.
- `narrative` (target `holdings`): the trust layout plus a two-column "Manager's Review" before the holdings. Six
  holdings have partial realisations described only in prose ("returned £10.3m ... achieving 1.8x cost and a 39% IRR
  and realising a gain of £4.6m over cost").
- `audited` (target `holdings`): condensed schedules in the audit-firm illustrative layout. A coloured header band
  (`condensed_kpmg`, sans) or ruled header (`condensed_serif`, Times), hairline rules under every row, footnote
  superscripts on names, "Other" aggregate rows, total labels that wrap with the cost embedded ("Total United States
  domiciled (cost $201,896,000)") when there is no cost column, % of net assets, fair value, unfunded commitments, and
  an optional realised gain (loss) column with exited positions (cost and fair value `—`). Each doc also has an
  auditors' report, a statement of assets and liabilities (or financial position) and notes. Crossed with:
  - accounting: US GAAP (whole dollars) or IFRS (EUR thousands, "Portfolio Statement", "Statement of Financial
    Position", "Net assets attributable to holders of redeemable participating shares").
  - multi_fund: `feeder_line` and `look_through` docs hold a feeder's statements followed by its master fund's;
    `umbrella` docs hold a combining balance sheet and one schedule per series (Series A/B/C).
- `gap-1`, `gap-2`: two scans from the original generator that close its pairwise gaps (scanned had never co-occurred
  with wide_typewriter, sector, dollars_first, millions, long or venture).

10 of the 25 docs are scanned with the same seeded skew, noise and JPEG as the older scans. `boxed_grid` is not used by
any new doc. Doc ids are stable labels; `meta.dimensions.length` is computed from the rendered page count and can
differ from the word in the id.

### GT conventions for the realistic families

- `fund_positions`: `{positions: FundPosition[], totals: {schedulePages, commitment, contributed, distributions, nav,
  total_value}}`, every amount `{value, raw}`. Money cells: `-` is 0. `NM` / `N/A` is `{value: null, raw}`.
  `net_irr` is in percent points (`"13.3%"` and `"13.3"` are both 13.3); `moic` is a multiple (`"1.45x"` is 1.45).
  `commitment_date` is ISO; `vintage` an integer. Only fields the table prints appear. Group subtotals and the
  distractor performance table are not rows. `total_value = nav + distributions` on every row.
- `instrument_type`: `Fund interest` or `Co-investment` on trust docs (the instrument is implied by the group); on
  audited docs it copies the printed investment-type heading without ", at fair value" (`Investments in private
  investment companies`, `Common stocks`, `Investment in master fund`).
- "Other" rows on condensed schedules are rows: `company_name` is `Other`, with the printed amounts. They are unique
  within a schedule.
- Exited positions on realised schedules are rows with `total_cost` and `fair_value` 0 (raw `—`) and a
  `realized_gain_loss`.
- `totalPartnersCapital` is the net assets line, whatever it is called: total partners' capital (GAAP), net assets
  attributable to holders of redeemable participating shares (IFRS funds), or net assets from the statement of
  financial position (trusts). `meta.net_assets_label` names it.
- `totalCost` comes from the cost column's total, or from the "(cost $X)" in the grand total label when the schedule
  has no cost column (its rows then carry no `total_cost`). Trust docs print no cost, so they have no `totalCost`.
- Narrative docs: `realized_gain_loss` is set only on holdings whose prose states the gain, raw as printed (`£4.6m`,
  value in whole pounds or euros). Fully realised funds that the prose mentions but the table no longer lists are not
  rows; they are in `meta.prose_only_exits`. Proceeds, multiples and IRRs are in `meta.prose_realisations`.
- Multi-fund (`meta.task.fund` names the fund the job asks for):
  - `feeder_line`: GT is the feeder's own schedule, one row for its investment in the master fund; the master's
    schedule in the same PDF is a distractor. Totals and partners' capital are the feeder's.
  - `look_through`: the task names the feeder with `look_through: true`; GT is the master fund's schedule as printed
    (100% of the master, not the feeder's pro-rata share, which is not printed), with the master's totals and
    partners' capital. `meta.feeder_share_of_master` holds the share.
  - `umbrella`: GT is the named series' schedule and its column of the combining balance sheet.
  `meta.funds_in_document` lists every fund in the PDF with its schedule pages and totals.
- `fund_attrs.accounting_method` is `U.S. GAAP` or `IFRS` (`n/a` for LP schedules).

### Corpus additions (seed 0)

dims = accounting / gains / multi_fund / numfmt / length; pages = total (target schedule pages).

| doc_id | family | style | dims | task | scanned | pages | rows |
|---|---|---|---|---|---|---|---|
| lp-01-text-summary-zebra | lp_schedule | lp_excel | n/a / realized / single / thousands_footer / medium | fund_positions | False | 2 (2) | 78 |
| lp-02-text-packet-grouped | lp_schedule | lp_excel | n/a / realized / single / millions_header / medium | fund_positions | False | 5 (2) | 46 |
| lp-03-scan-summary-zebra | lp_schedule | lp_excel | n/a / realized / single / thousands_footer / short | fund_positions | True | 1 (1) | 40 |
| lp-04-text-performance | lp_schedule | lp_excel | n/a / realized / single / dollars / medium | fund_positions | False | 2 (2) | 52 |
| lp-05-scan-packet-perf-first | lp_schedule | lp_excel | n/a / realized / single / thousands_footer / short | fund_positions | True | 3 (1) | 34 |
| lp-06-text-long-grouped | lp_schedule | lp_excel | n/a / realized / single / thousands_header / long | fund_positions | False | 4 (4) | 150 |
| tr-01-text-gbp-tabs | trust_portfolio | trust_dense | ifrs / unrealized / single / gbp_thousands / medium | holdings | False | 5 (3) | 190 |
| tr-02-scan-gbp-tabs | trust_portfolio | trust_dense | ifrs / unrealized / single / gbp_thousands / medium | holdings | True | 4 (2) | 130 |
| tr-03-text-eur-long | trust_portfolio | trust_dense | ifrs / unrealized / single / eur_thousands / long | holdings | False | 7 (5) | 330 |
| tr-04-scan-eur-short | trust_portfolio | trust_dense | ifrs / unrealized / single / eur_thousands / medium | holdings | True | 4 (2) | 62 |
| nr-01-text-gbp-review | narrative | trust_dense | ifrs / realized / single / gbp_thousands / medium | holdings | False | 5 (2) | 120 |
| nr-02-text-eur-review | narrative | trust_dense | ifrs / realized / single / eur_thousands / medium | holdings | False | 6 (3) | 140 |
| nr-03-scan-gbp-review | narrative | trust_dense | ifrs / realized / single / gbp_thousands / medium | holdings | True | 5 (2) | 66 |
| au-01-text-gaap-fof | audited | condensed_kpmg | us_gaap / unrealized / single / dollars_full / short | holdings | False | 5 (1) | 31 |
| au-02-text-gaap-direct-realized | audited | condensed_serif | us_gaap / realized / single / dollars_full / medium | holdings | False | 5 (2) | 53 |
| au-03-scan-ifrs-fof | audited | condensed_kpmg | ifrs / unrealized / single / eur_thousands / medium | holdings | True | 5 (2) | 43 |
| au-04-text-feeder-line | audited | condensed_serif | us_gaap / unrealized / feeder_line / dollars_full / short | holdings, fund `Ottercombe Partners (Onshore) Feeder, L.P.` | False | 9 (1) | 1 |
| au-05-text-feeder-lookthrough | audited | condensed_kpmg | us_gaap / unrealized / look_through / dollars_full / medium | holdings, fund `Silverdale Access Feeder Fund, L.P.`, look_through | False | 8 (2) | 34 |
| au-06-scan-umbrella-ifrs-realized | audited | condensed_kpmg | ifrs / realized / umbrella / eur_thousands / short | holdings, fund `Sablewood Private Equity Series LLC—Series B` | True | 6 (1) | 23 |
| au-07-text-umbrella-gaap | audited | condensed_serif | us_gaap / unrealized / umbrella / dollars_full / medium | holdings, fund `Kestrelmoor Private Markets Trust—Series B` | False | 8 (2) | 22 |
| au-08-scan-feeder-lookthrough-ifrs | audited | condensed_serif | ifrs / unrealized / look_through / eur_thousands / short | holdings, fund `Brackenridge Offshore Feeder Fund ICAV`, look_through | True | 8 (1) | 28 |
| au-09-text-ifrs-feeder-line-realized | audited | condensed_kpmg | ifrs / realized / feeder_line / eur_thousands / short | holdings, fund `Silverdale Access Feeder Fund ICAV` | False | 8 (1) | 1 |
| au-10-text-gaap-fof-realized-long | audited | condensed_serif | us_gaap / realized / single / dollars_full / long | holdings | False | 8 (5) | 151 |
| gap-1-scan-wide-venture-sector | statement | wide_typewriter | us_gaap / unrealized / single / dollars_first / short | holdings | True | 8 (1) | 12 |
| gap-2-scan-classic-venture-long-millions | statement | classic_serif | us_gaap / unrealized / single / millions / long | holdings | True | 14 (7) | 150 |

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

### Tracing to LangSmith

    AUTODOC_ANTHROPIC_API_KEY=... LANGSMITH_API_KEY=... \
      node scripts/run-eval.ts --docs synth-01 --trace

Each document is one trace (job, agent turns, codemode scripts, tools, sandbox execs, model calls) in the project
`LANGSMITH_PROJECT` (default `autodoc-etl-eval`). Tracing is on whenever `LANGSMITH_API_KEY` is set;
`--no-trace` turns it off. Add `LANGSMITH_ENDPOINT=https://eu.api.smith.langchain.com` for the EU region.
Prompts, model output and scripts are recorded only with `AUTODOC_TRACE_CONTENT=1`. See "Tracing" in `docs/design.md`.

Every run gets an experiment id (`--experiment <id>`, default `exp-<UTC time>-<hex>`), tagged on its traces and written
with each doc's `trace_id` to `<doc>.run.json` and `report.json`. The review UI shows both; set
`AUTODOC_LANGSMITH_TRACE_URL` to a URL template with `{trace_id}` or `{trace_uuid}` to make the trace id a link.

## Review UI

    uv run evals/synth/review/server.py [--port 8765] [--pred evals/synth/pred]

Inline uv script metadata (duckdb is its only dependency), so it needs no project or lockfile. Open http://127.0.0.1:8765/ to
see each doc's PDF beside the GT and prediction rows, the score.py metrics, and the run's experiment and trace ids.
Annotations are saved to `evals/synth/annotations/<doc_id>.json`.

## Traces

    LANGSMITH_API_KEY=... uv run evals/synth/traces.py fetch [--pred evals/synth/pred | --experiment <id>]

Pulls every run of each trace into a local DuckDB file, `evals/synth/traces.duckdb` (git-ignored; `--db` moves it). With
`--pred` it takes the `trace_id` from each `*.run.json`; with `--experiment` it takes every trace tagged
`experiment_id:<id>`. It reads `LANGSMITH_PROJECT` (default `autodoc-etl-eval`) and `LANGSMITH_ENDPOINT`. Re-running it
replaces runs by id. The views `trace_summary` (per trace) and `trace_spans` (flat ordered tree) are plain SQL, so
`duckdb evals/synth/traces.duckdb` answers questions the panel does not.

The review UI opens that file read-only (`--db` to point elsewhere) and adds a collapsible Trace panel per doc: turns,
scripts, tool calls by op, llm calls, cache hits, paid calls, rereads (a paid call on an item already paid for earlier in the
trace), cost, tokens, errors and latency, then each span indented by depth with op, item ref, cache hit or paid, cost,
duration and error. Without the file the panel is hidden. `uv run evals/synth/traces.py selftest` checks the summary
numbers against `evals/synth/fixtures/trace_runs.json`.
