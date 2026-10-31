"""LP-side holdings schedules: a pension plan's private-markets summary exported from a spreadsheet.

One row per fund commitment, not per portfolio company, so the target is `fund_positions`, not `holdings`. The look
follows public pension board packets: a boxed title, bold multi-row headers with formula letters ("Commitment (A)",
"Total Value (C+D)"), light-blue zebra rows, a `$` in its own column apart from the number, M/D/YYYY dates, `-` and
`NM` cells, and the units only in the page footer. Variants turn those features on and off and add a packet layout
where a performance table sits beside the summary (only one of them is the target).
"""
from __future__ import annotations

import datetime as dt
import random
from dataclasses import dataclass, field
from pathlib import Path

from pe_common import (A4_L, LETTER_L, Pen, commas, date_us, fund_name, money, num_txt, rg, tw, two_pass, wchoice)

CLASSES = ["PE", "RE", "IN", "AC", "NR"]
CLASS_W = [50, 15, 12, 15, 8]
CLASS_NAME = {"PE": "Private Equity", "RE": "Real Estate", "IN": "Infrastructure", "AC": "Alternative Credit",
              "NR": "Natural Resources"}
PLANS = ["Granite Coast Public Employees' Retirement System", "Tri-County Educators' Retirement Board",
         "Westmarch Municipal Pension Fund", "Lake Orrin State Retirement Association"]
PLAN_SHORT = {PLANS[0]: "GCPERS", PLANS[1]: "TCERB", PLANS[2]: "WMPF", PLANS[3]: "LOSRA"}
ZEBRA = (0.74, 0.87, 0.92)
COMMIT_K = [5000, 10000, 12050, 15000, 20000, 25000, 30000, 35000, 40000, 50000, 60000, 63791, 75000, 100000,
            122000, 150000]


@dataclass
class LpSpec:
    doc_id: str
    dims: dict
    flags: set
    seed: int
    rows: int
    task: dict = field(default_factory=lambda: {"target": "fund_positions"})


@dataclass
class Pos:
    name: str
    cls: str
    date: dt.date
    vintage: int
    commitment: int
    contributed: int
    distributions: int
    nav: int
    irr: float | None
    perf: dict
    page: int = 0
    cells: dict = field(default_factory=dict)

    @property
    def total_value(self):
        return self.distributions + self.nav

    @property
    def tvpi(self):
        return None if self.contributed == 0 else round(self.total_value / self.contributed, 2)


def make_lp_specs(seed: int) -> list[LpSpec]:
    base = seed * 100000 + 6000

    def D(layout, units, scanned, **kw):
        return {"family": "lp_schedule", "style": "lp_excel", "layout": layout, "numfmt": units, "accounting": "n/a",
                "gains": "realized", "multi_fund": "single", "target": "fund_positions", "scanned": scanned, **kw}

    rows = [
        ("lp-01-text-summary-zebra", D("summary", "thousands_footer", False), {"zebra", "dollar_col", "lettered"}, 78),
        ("lp-02-text-packet-grouped", D("packet", "millions_header", False),
         {"rules", "grouped", "tvpi", "packet", "repeat_header"}, 46),
        ("lp-03-scan-summary-zebra", D("summary", "thousands_footer", True),
         {"zebra", "dollar_col", "lettered", "repeat_header", "scan"}, 40),
        ("lp-04-text-performance", D("performance", "dollars", False), {"perf_target", "repeat_header"}, 52),
        ("lp-05-scan-packet-perf-first", D("packet", "thousands_footer", True),
         {"zebra", "dollar_col", "lettered", "packet", "perf_first", "scan"}, 34),
        ("lp-06-text-long-grouped", D("summary", "thousands_header", False),
         {"rules", "dollar_col", "grouped", "repeat_header", "lettered"}, 150),
    ]
    return [LpSpec(i, d, f, base + k, n) for k, (i, d, f, n) in enumerate(rows)]


# ----------------------------------------------------------------------------
# Data
# ----------------------------------------------------------------------------
UNITS = {"thousands_footer": (1000, 0), "thousands_header": (1000, 0), "millions_header": (1_000_000, 1),
         "dollars": (1, 0)}


def build(spec: LpSpec):
    rng = random.Random(spec.seed)
    div, dec = UNITS[spec.dims["numfmt"]]
    g = div // (10 ** dec)
    pe = rng.choice([dt.date(2025, 6, 30), dt.date(2025, 3, 31), dt.date(2024, 12, 31)])
    used: set = set()
    out = []
    for _ in range(spec.rows):
        cls = wchoice(rng, CLASSES, CLASS_W)
        vintage = rng.randint(pe.year - 16, pe.year)
        date = dt.date(vintage, rng.randint(1, 12), rng.randint(1, 28))
        if date > pe:
            date = pe - dt.timedelta(days=rng.randint(10, 80))
            vintage = date.year
        commitment = rg(rng.choice(COMMIT_K) * 1000 * (1 if spec.dims["numfmt"] != "dollars" else rng.uniform(0.6, 1.4)), g)
        age = (pe - date).days / 365.25
        drawn = min(rng.uniform(0.92, 1.16), max(0.0, age / 5 + rng.uniform(-0.15, 0.1)))
        contributed = rg(commitment * drawn, g) if rng.random() > 0.03 else 0
        mult = max(0.05, rng.gauss(0.55 + age * 0.09, 0.3))
        dist_share = min(1.0, max(0.0, (age - 3) / 9 + rng.uniform(-0.15, 0.15)))
        tv = contributed * mult
        distributions = rg(tv * dist_share, g) if age > 2.5 and rng.random() > 0.08 else 0
        exited = age > 11 and rng.random() < 0.35
        nav = 0 if exited else max(0, rg(tv - distributions, g))
        tvpi = (distributions + nav) / contributed if contributed else 0
        irr = None if age < 2.2 or contributed == 0 or tvpi == 0 else round(
            (tvpi ** (1 / max(1.5, age * 0.6)) - 1) * 100 + rng.gauss(0, 1.5), 1)
        perf = {k: (None if age < y else round(rng.gauss(10, 12), rng.choice([2, 2, 2, 1, 0])))
                for k, y in (("qtd", 1), ("ytd", 1), ("y1", 1), ("y3", 3), ("y5", 5), ("y10", 10))}
        perf["incep"] = irr
        out.append(Pos(fund_name(rng, cls, used, lp=spec.dims["layout"] == "performance"), cls, date, vintage,
                       commitment, contributed, distributions, nav, irr, perf))
    if "grouped" in spec.flags:
        out.sort(key=lambda p: (CLASSES.index(p.cls), p.name))
    else:
        out.sort(key=lambda p: p.name)
    return out, pe, div, dec


# ----------------------------------------------------------------------------
# Layout
# ----------------------------------------------------------------------------
@dataclass
class Col:
    key: str
    head: list
    w: float
    align: str = "r"
    dollar: bool = False


def summary_cols(spec: LpSpec, dollars: bool) -> list[Col]:
    L = "lettered" in spec.flags
    cols = [Col("name", ["Fund Name"], 196, "l"), Col("cls", ["Asset", "Class"], 34, "c"),
            Col("commitment", ["Commitment", "(A)" if L else ""], 62, dollar=dollars),
            Col("date", ["Date of", "Commitment"], 58),
            Col("contributed", ["Amount", "Contributed", "(B)" if L else ""], 62, dollar=dollars),
            Col("distributions", ["Total", "Distributions", "(C)" if L else ""], 62, dollar=dollars),
            Col("nav", ["Current Market", "Value", "(D)" if L else ""], 62, dollar=dollars),
            Col("total_value", ["Total Value", "(C+D)" if L else ""], 62, dollar=dollars)]
    if "tvpi" in spec.flags:
        cols.append(Col("tvpi", ["TVPI", "(C+D)/B" if L else ""], 40))
    cols.append(Col("irr", ["Interim", "Net IRR"], 44))
    return [Col(c.key, [h for h in c.head if h], c.w, c.align, c.dollar) for c in cols]


def perf_cols() -> list[Col]:
    return [Col("name", ["Partnership Name"], 238, "l"), Col("vintage", ["Vintage"], 40),
            Col("commitment", ["Commitment", "($)"], 66)] + [
        Col(k, [h, "(%)"], 44) for k, h in (("qtd", "QTD IRR"), ("ytd", "YTD IRR"), ("y1", "1 Yr IRR"),
                                             ("y3", "3 Yr IRR"), ("y5", "5 Yr IRR"), ("y10", "10 Yr IRR"))] + [
        Col("incep", ["Inception", "IRR (%)"], 48)]


def irr_txt(v, style):
    if v is None:
        return "NM" if style == "summary" else "N/A"
    if style == "summary":
        return f"{v:.1f}%"
    return f"{v:g}" if abs(v - round(v)) > 1e-9 else (f"{v:.2f}" if v != 0 else "0.00")


def cells(p: Pos, div, dec, style):
    if style == "perf":
        c = {"name": p.name, "vintage": str(p.vintage), "commitment": commas(p.commitment)}
        c.update({k: irr_txt(p.perf[k], "perf") for k in ("qtd", "ytd", "y1", "y3", "y5", "y10", "incep")})
        return c
    n = lambda v: num_txt(v, div, "-", decimals=dec)
    return {"name": p.name, "cls": p.cls, "commitment": n(p.commitment), "date": date_us(p.date),
            "contributed": n(p.contributed), "distributions": n(p.distributions), "nav": n(p.nav),
            "total_value": n(p.total_value), "tvpi": "NM" if p.tvpi is None else f"{p.tvpi:.2f}x",
            "irr": irr_txt(p.irr, "summary")}


@dataclass
class Row:
    kind: str  # item | sub | total | head
    c: dict
    pos: Pos | None = None


def table_rows(spec, ps, div, dec, style):
    rows = []
    n = lambda v: num_txt(v, div, "-", decimals=dec)
    keys = ("commitment", "contributed", "distributions", "nav", "total_value")

    def agg(group, label):
        s = {k: sum(getattr(p, k) for p in group) for k in keys}
        c = {"name": label, **{k: n(v) for k, v in s.items()}}
        if style == "perf":
            c = {"name": label, "commitment": commas(s["commitment"])}
        return c, s

    groups = [(cls, [p for p in ps if p.cls == cls]) for cls in CLASSES] if "grouped" in spec.flags else [(None, ps)]
    sums = []
    for cls, group in groups:
        if not group:
            continue
        if cls is not None:
            rows.append(Row("head", {"name": CLASS_NAME[cls]}))
        for p in group:
            p.cells = cells(p, div, dec, style)
            rows.append(Row("item", p.cells, p))
        if cls is not None:
            c, s = agg(group, f"Total {CLASS_NAME[cls]}")
            rows.append(Row("sub", c))
            sums.append({"group": CLASS_NAME[cls], "rows": len(group), **s})
    c, s = agg(ps, "Total Private Markets" if style != "perf" else "Total Portfolio")
    rows.append(Row("total", c))
    return rows, s, c, sums


# ----------------------------------------------------------------------------
# Rendering
# ----------------------------------------------------------------------------
class Table:
    def __init__(self, spec, cols, rows, body=7.2, row_h=10.6):
        self.spec, self.cols, self.rows, self.body, self.row_h = spec, cols, rows, body, row_h

    def xs(self, pen):
        total = sum(c.w for c in self.cols)
        x = (pen.w - total) / 2
        out = []
        for c in self.cols:
            out.append(x)
            x += c.w
        return out

    def header(self, pen, y):
        xs = self.xs(pen)
        nlines = max(len(c.head) for c in self.cols)
        band = "band_header" in self.spec.flags or self.cols[0].key == "name" and self.cols[1].key == "vintage"
        hh = nlines * (self.body + 1.6) + 4
        if band:
            pen.rect(xs[0] - 3, y - hh + 2, sum(c.w for c in self.cols) + 6, hh, ZEBRA)
        color = (0, 0, 0)
        for c, x in zip(self.cols, xs):
            for k, h in enumerate(reversed(c.head)):
                yy = y - hh + 5 + k * (self.body + 1.6)
                ax = x + 2 if c.align == "l" else (x + c.w / 2 if c.align == "c" else x + c.w - 2)
                pen.text(ax, yy, h, "Helvetica-Bold", self.body, c.align, color)
        if not band:
            pen.line(xs[0], y - hh + 2.5, xs[-1] + self.cols[-1].w, 0.5)
        return y - hh - 1

    def draw_row(self, pen, y, r: Row, zebra_on: bool):
        xs = self.xs(pen)
        width = sum(c.w for c in self.cols)
        bold = r.kind in ("sub", "total", "head")
        font = "Helvetica-Bold" if bold else "Helvetica"
        if zebra_on:
            pen.rect(xs[0] - 3, y - 2.6, width + 6, self.row_h, ZEBRA)
        if "rules" in self.spec.flags and r.kind == "item":
            pen.line(xs[0], y - 2.6, xs[0] + width, 0.15, (0.6, 0.6, 0.6))
        if r.kind in ("sub", "total"):
            pen.line(xs[2] if r.kind == "sub" else xs[0], y + self.row_h - 2.8, xs[0] + width, 0.5)
        if r.kind == "total":
            pen.line(xs[0], y - 3.4, xs[0] + width, 0.5)
            pen.line(xs[0], y - 4.6, xs[0] + width, 0.5)
        for c, x in zip(self.cols, xs):
            s = r.c.get(c.key, "")
            if s == "":
                continue
            if c.dollar and r.kind != "head":
                pen.text(x + 3, y, "$", font, self.body)
            ax = x + 2 if c.align == "l" else (x + c.w / 2 if c.align == "c" else x + c.w - 2)
            if c.align == "l" and tw(s, font, self.body) > c.w - 4:
                while tw(s + ".", font, self.body) > c.w - 4:
                    s = s[:-1]
            pen.text(ax, y, s, font, self.body, c.align)


def lp_render(spec, ps, pe, div, dec, plan, path):
    flags = spec.flags
    layout = spec.dims["layout"]
    pagesize = LETTER_L if "a4" not in flags else A4_L
    dollars = "dollar_col" in flags
    style = "perf" if layout == "performance" else "summary"
    sm_cols = perf_cols() if style == "perf" else summary_cols(spec, dollars)
    sm_rows, sm_tot, sm_total_cells, groups = table_rows(spec, ps, div, dec, style)
    tables = [(style, sm_cols, sm_rows, True)]
    if layout == "packet":
        perf_ps = [p for p in ps if p.irr is not None or p.vintage <= pe.year - 1]
        pf_rows, _, _, _ = table_rows(LpSpec(spec.doc_id, spec.dims, {"repeat_header"}, spec.seed, 0), perf_ps, 1, 0, "perf")
        for r in pf_rows:
            if r.pos is not None:
                r.c = cells(r.pos, 1, 0, "perf")
        perf = ("perf", perf_cols(), pf_rows, False)
        tables = [perf, tables[0]] if "perf_first" in flags else [tables[0], perf]
        for p in ps:
            p.cells = cells(p, div, dec, "summary")
    units = {"thousands_footer": "(all dollar amounts in thousands)", "thousands_header": "(Dollars in Thousands)",
             "millions_header": "($ in millions)", "dollars": "(in U.S. dollars)"}[spec.dims["numfmt"]]
    short = PLAN_SHORT[plan]
    asof = f"{pe.month:02d}/{pe.day:02d}/{pe.year}"
    target_pages: list = []

    def render(pen: Pen):
        target_pages.clear()
        if layout == "packet":
            cover(pen, plan, pe)
            pen.next_page()
        for t_i, (kind, cols, rows, is_target) in enumerate(tables):
            tb = Table(spec, cols, rows)
            first = True
            y = None
            zebra_i = 0
            for r in rows:
                if y is None or y < 52:
                    if y is not None:
                        page_chrome(pen)
                        pen.next_page()
                    y = pen.h - 40
                    if first:
                        y = title(pen, y, kind, short, plan, asof)
                    if first or "repeat_header" in flags:
                        y = tb.header(pen, y)
                    if not first and "repeat_header" in flags and kind == "summary":
                        pass
                    first = False
                    if is_target:
                        target_pages.append(pen.n)
                    y -= tb.row_h
                    zebra_i = 0
                if r.kind == "head":
                    y -= 3
                tb.draw_row(pen, y, r, "zebra" in flags and r.kind == "item" and zebra_i % 2 == 1)
                if r.pos is not None and is_target:
                    r.pos.page = pen.n
                zebra_i += r.kind == "item"
                y -= tb.row_h + (3 if r.kind == "sub" else 0)
            if is_target:
                spec_note(pen, y, kind)
            page_chrome(pen)
            if t_i < len(tables) - 1:
                pen.next_page()
        return pen.finish()

    def title(pen, y, kind, short, plan, asof):
        if kind == "perf":
            pen.text(pen.w / 2, y - 6, plan, "Helvetica-Bold", 11, "c")
            pen.text(pen.w / 2, y - 19, "Trailing Period Performance Summary", "Helvetica", 9, "c")
            pen.text(pen.w / 2, y - 31, asof.lstrip("0").replace("/0", "/"), "Helvetica-Bold", 8, "c")
            return y - 40
        t = f"{short} Private Market Investments Summary: {asof}"
        if "boxed_title" in flags or spec.dims["numfmt"] == "thousands_footer":
            pen.c.setLineWidth(0.8)
            pen.c.rect(54, y - 22, pen.w - 108, 22, fill=0, stroke=1)
            pen.text(pen.w / 2, y - 16, t, "Helvetica-Bold", 14, "c")
            y -= 30
        else:
            pen.text(pen.w / 2, y - 12, t, "Helvetica-Bold", 12, "c")
            pen.text(pen.w / 2, y - 25, units, "Helvetica", 8.5, "c")
            y -= 34
        return y

    def page_chrome(pen):
        if spec.dims["numfmt"] == "thousands_footer":
            pen.text(54, 32, units, "Helvetica", 7.4)
        pen.text(pen.w / 2, 32, f"Page {pen.n}", "Helvetica", 7.4, "c")

    def spec_note(pen, y, kind):
        if kind == "summary" and "lettered" in flags and y > 70:
            pen.text(64, y - 6, "Total Value equals Total Distributions (C) plus Current Market Value (D). "
                     "NM: not meaningful for funds in their first two years.", "Helvetica-Oblique", 6.5)

    total = two_pass(render, path, pagesize, f"{short} private markets summary")
    return total, sorted(set(target_pages)), sm_tot, sm_total_cells, groups


def cover(pen: Pen, plan, pe):
    y = pen.h - 80
    pen.text(72, y, plan, "Helvetica-Bold", 13)
    pen.text(72, y - 18, "Investment Committee Meeting Materials", "Helvetica", 10)
    pen.text(72, y - 32, f"Private Markets Program Review as of {pe:%B} {pe.day}, {pe.year}", "Helvetica", 10)
    body = ["The following pages summarise the plan's commitments to private market partnerships. The investment",
            "summary reports commitments, cumulative contributions and distributions, and the current market value",
            "reported by each general partner, lagged one quarter where final statements were not yet available.",
            "The performance summary reports time-weighted trailing returns and since-inception internal rates of",
            "return. Returns for partnerships in their first two years are not meaningful and are shown as N/A or NM."]
    for k, s in enumerate(body):
        pen.text(72, y - 70 - k * 13, s, "Helvetica", 9.5)
    pen.text(72, y - 150, "Contents", "Helvetica-Bold", 10)
    for k, s in enumerate(["Private Market Investments Summary", "Trailing Period Performance Summary"]):
        pen.text(84, y - 166 - k * 13, s, "Helvetica", 9.5)


# ----------------------------------------------------------------------------
# Document + ground truth
# ----------------------------------------------------------------------------
def make_doc(spec: LpSpec, pdf_path: Path):
    ps, pe, div, dec = build(spec)
    plan = random.Random(spec.seed + 1).choice(PLANS)
    total, pages, sums, total_cells, groups = lp_render(spec, ps, pe, div, dec, plan, pdf_path)
    perf = spec.dims["layout"] == "performance"
    rows = []
    for p in ps:
        c = p.cells
        if perf:
            row = {"fund_name": p.name, "vintage": p.vintage, "commitment": money(p.commitment, c["commitment"]),
                   "net_irr": pct(p.perf["incep"], c["incep"])}
        else:
            row = {"fund_name": p.name, "asset_class": p.cls, "commitment_date": p.date.isoformat(),
                   "commitment": money(p.commitment, c["commitment"]),
                   "contributed": money(p.contributed, c["contributed"]),
                   "distributions": money(p.distributions, c["distributions"]),
                   "nav": money(p.nav, c["nav"]), "total_value": money(p.total_value, c["total_value"])}
            if "tvpi" in spec.flags:
                row["moic"] = {"value": p.tvpi, "raw": c["tvpi"]}
            row["net_irr"] = pct(p.irr, c["irr"])
        row["source"] = {"page": p.page}
        rows.append(row)
    keys = ("commitment",) if perf else ("commitment", "contributed", "distributions", "nav", "total_value")
    totals = {"schedulePages": pages, **{k: money(sums[k], total_cells[k]) for k in keys}}
    visible = sorted({k for r in rows for k in r if k != "source"})
    meta = {
        "doc_id": spec.doc_id, "pdf": f"{spec.doc_id}.pdf", "generator": "autodoc_etl/evals/synth/generate.py (lp_schedule.py)",
        "seed": spec.seed, "task": spec.task,
        "dimensions": {**spec.dims, "length": "long" if len(pages) >= 4 else ("medium" if len(pages) > 1 else "short"),
                       "flags": sorted(spec.flags)},
        "edge_case": "", "units": div, "units_label": spec.dims["numfmt"], "currency": "USD",
        "text_layer": not spec.dims["scanned"], "page_count": total, "target_page_count": len(pages),
        "expected_row_count": len(rows), "visible_fields": visible, "page_numbering": "1-based physical page index",
        "period_end": pe.isoformat(), "group_subtotals": groups, "plan": plan,
    }
    fund_attrs = {"fund_name": plan, "period_end": pe.isoformat(), "accounting_method": "n/a",
                  "fund_type": "Pension plan private markets program"}
    return {"fund_positions": {"positions": rows, "totals": totals}, "fund_attrs": fund_attrs, "meta": meta}, total, len(pages), len(rows)


def pct(v, raw):
    return {"value": v, "raw": raw}
