"""Listed private-equity trust annual reports: dense, rule-free "Portfolio Holdings" pages, and a narrative variant.

The holdings pages follow a fund-of-funds trust's strategic report: a two-tone title, about 70 rows a page in tiny
type, no column rules, a hairline only above each bold coloured group total ("Total Buyout Funds - UK"), a geographic
focus column, valuation in GBP'000 or EUR'000 with % of total portfolio, `-` for small values, and a navigation strip of
side tabs on the page edge. Accounts are IFRS: net assets come from a "Statement of Financial Position".

`narrative` documents add a manager's review written as two-column prose before the holdings. Realised gains for some
holdings are stated only there; ground truth puts them on those holdings as `realized_gain_loss`.
"""
from __future__ import annotations

import datetime as dt
import random
from dataclasses import dataclass, field
from pathlib import Path

from pe_common import A4, Pen, UK_AUDITORS, money, num_txt, rg, tw, two_pass, wchoice

NAVY = (0.09, 0.23, 0.40)
TEAL = (0.12, 0.55, 0.70)
TAB = (0.62, 0.80, 0.90)
GREY = (0.35, 0.35, 0.35)
TRUSTS = [("Hollinsway Private Equity Trust PLC", "Hollinsway Asset Management Limited"),
          ("Caldermere Private Capital Trust PLC", "Caldermere Partners LLP"),
          ("Ravensholt Global Private Equity plc", "Ravensholt Investment Managers Limited")]
STRATEGY = ["Buyout Funds", "Growth Funds", "Secondary Funds", "Direct – Co-investments"]
REGIONS = {
    "GBP": [("UK", ["United Kingdom"]), ("Pan European", ["Europe", "Northern Europe", "Western Europe", "Global"]),
            ("Continental Europe", ["DACH", "France", "Nordic", "Benelux", "Spain", "Italy", "Poland", "Finland",
                                    "Eastern Europe"]),
            ("North America", ["USA", "North America"]), ("Global", ["Global"])],
    "EUR": [("Pan European", ["Europe", "Western Europe", "Global"]),
            ("DACH", ["DACH", "Germany", "Austria", "Switzerland"]), ("Southern Europe", ["Spain", "Italy", "Portugal"]),
            ("Nordic", ["Nordic", "Sweden", "Finland", "Denmark"]), ("North America", ["USA", "North America"])],
}
FUND_STEM = ["Arbrook", "Belcaro", "Corvalis", "Draycote", "Esterhal", "Finchmere", "Galloway Bay", "Harrowden",
             "Isarvale", "Jorvik", "Kelderan", "Lumenor", "Montclere", "Nordhavn", "Ostrava Growth", "Penrith",
             "Quintara", "Rhosneigr", "Solvane", "Tavistow", "Umbria Capital", "Valtersen", "Wendling", "Ysolde",
             "Zandvoort", "Aldermoor", "Brisante", "Cimarron Vale", "Delamere", "Ellerby", "Fjordline", "Grantley",
             "Hestia Partners", "Ilkerton", "Kastelholm", "Lindenau", "Marisco", "Nevers Capital", "Orvieto",
             "Pallant", "Ravello", "Sorrento Partners", "Tregarth", "Uskmouth", "Vastera", "Wolvercote"]
FUND_SUFFIX = ["", " Fund", " Partners", " Capital", " Equity", " Buyout Fund", " Growth"]
COMPANY_STEM = ["Brightwell", "Corrigan", "Dunlin", "Elsworth", "Fairlop", "Glenmore", "Hartfield", "Inglenook",
                "Kittiwake", "Lanyard", "Merriott", "Nettlebed", "Oxbury", "Pendle", "Quayside", "Rookwood"]
COMPANY_TAIL = ["Healthcare", "Software", "Logistics", "Foods", "Testing Services", "Engineering", "Education"]
TABS = ["Overview", "Chairman's Statement", "Strategic Report", "Governance Report", "Auditor's Report",
        "Financial Report", "AGM", "Other Information"]
ROMAN = ["II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII", "XVII"]


@dataclass
class TrSpec:
    doc_id: str
    dims: dict
    flags: set
    seed: int
    rows: int
    task: dict = field(default_factory=lambda: {"target": "holdings"})


@dataclass
class Pos:
    name: str
    instr: str
    group: str
    geo: str
    fv: int
    cost: int = 0
    realized: int | None = None
    proceeds: int = 0
    multiple: float = 0.0
    irr: int = 0
    page: int = 0
    cell: str = ""
    pct: str = ""


def make_tr_specs(seed: int) -> list[TrSpec]:
    base = seed * 100000 + 7000

    def D(family, ccy, scanned, length, **kw):
        return {"family": family, "style": "trust_dense", "numfmt": f"{ccy.lower()}_thousands", "currency": ccy,
                "accounting": "ifrs", "gains": "realized" if family == "narrative" else "unrealized",
                "multi_fund": "single", "target": "holdings", "scanned": scanned, "length": length,
                "fund_type": "fof", **kw}

    rows = [
        ("tr-01-text-gbp-tabs", D("trust_portfolio", "GBP", False, "medium"), {"tabs"}, 190),
        ("tr-02-scan-gbp-tabs", D("trust_portfolio", "GBP", True, "medium"), {"tabs", "scan"}, 130),
        ("tr-03-text-eur-long", D("trust_portfolio", "EUR", False, "long"), {"coinvest"}, 330),
        ("tr-04-scan-eur-short", D("trust_portfolio", "EUR", True, "short"), {"tabs", "coinvest", "scan"}, 62),
        ("nr-01-text-gbp-review", D("narrative", "GBP", False, "medium"), {"tabs", "prose"}, 120),
        ("nr-02-text-eur-review", D("narrative", "EUR", False, "medium"), {"prose", "coinvest"}, 140),
        ("nr-03-scan-gbp-review", D("narrative", "GBP", True, "short"), {"tabs", "prose", "scan"}, 66),
    ]
    return [TrSpec(i, d, f, base + k, n) for k, (i, d, f, n) in enumerate(rows)]


# ----------------------------------------------------------------------------
# Data
# ----------------------------------------------------------------------------
def build(spec: TrSpec):
    rng = random.Random(spec.seed)
    ccy = spec.dims["currency"]
    regions = REGIONS[ccy]
    strategies = STRATEGY if "coinvest" in spec.flags else STRATEGY[:3]
    used: set = set()
    groups: dict = {}
    for _ in range(spec.rows):
        strat = wchoice(rng, strategies, [60, 12, 10, 18][:len(strategies)])
        region, geos = wchoice(rng, regions, [30, 25, 25, 12, 8])
        if strat == "Direct – Co-investments":
            for _ in range(99):
                name = f"{rng.choice(COMPANY_STEM)} {rng.choice(COMPANY_TAIL)}"
                if name not in used:
                    break
            instr = "Co-investment"
        else:
            for _ in range(99):
                name = f"{rng.choice(FUND_STEM)}{rng.choice(FUND_SUFFIX)}"
                if rng.random() < 0.65:
                    name += f" {rng.choice(ROMAN)}"
                if name not in used:
                    break
            instr = "Fund interest"
        used.add(name)
        size = rng.lognormvariate(7.6, 1.25)
        if rng.random() < 0.08:
            size = rng.uniform(1, 90)
        fv = rg(size * 1000, 1000)
        if fv == 0:
            fv = 1000
        geo = "United Kingdom" if region == "UK" else rng.choice(geos)
        key = (strat, region)
        groups.setdefault(key, []).append(Pos(name, instr, f"{strat} – {region}", geo, fv))
    ordered = []
    for strat in strategies:
        for region, _ in regions:
            g = groups.get((strat, region))
            if g:
                g.sort(key=lambda p: -p.fv)
                ordered.append((f"{strat} – {region}", g))
    total = sum(p.fv for _, g in ordered for p in g)
    for _, g in ordered:
        for p in g:
            p.cell = num_txt(p.fv, 1000)
            share = p.fv / total * 100
            p.pct = "-" if share < 0.05 else f"{share:.1f}"
    return ordered, total, rng


# ----------------------------------------------------------------------------
# Rendering
# ----------------------------------------------------------------------------
BODY, ROW = 5.3, 7.0


def side_tabs(pen: Pen, active: str):
    x = pen.w - 22
    n = len(TABS)
    top, bottom = pen.h - 20, 80
    h = (top - bottom) / n
    for k, t in enumerate(TABS):
        y0 = top - (k + 1) * h + 2
        pen.rect(x, y0, 22, h - 4, NAVY if t == active else TAB)
        pen.c.saveState()
        pen.c.translate(x + 13.5, y0 + (h - 4) / 2)
        pen.c.rotate(-90)
        pen.text(0, 0, t, "Helvetica-Bold", 5.6, "c", (1, 1, 1))
        pen.c.restoreState()


def running(pen: Pen, section: str, year: int, tabs: bool):
    right = pen.w - (40 if tabs else 30)
    pen.text(right, pen.h - 42, section, "Helvetica-Bold", 8.5, "r")
    pen.line(40, pen.h - 50, right, 0.4, (0.6, 0.6, 0.6))
    if tabs:
        side_tabs(pen, section)


def report_footer(pen: Pen, trust: str, year: int, tabs: bool):
    right = pen.w - (40 if tabs else 30)
    if pen.n % 2:
        pen.text(right - 14, 36, f"Annual Report and Audited Financial Statements {year} |", "Helvetica", 7.5, "r", GREY)
        pen.text(right, 36, str(pen.n + 6), "Helvetica-Bold", 8, "r", TEAL)
    else:
        pen.text(40, 36, str(pen.n + 6), "Helvetica-Bold", 8, "l", TEAL)
        pen.text(56, 36, f"| {trust}", "Helvetica", 7.5, "l", GREY)


def holdings_pages(pen: Pen, spec, ordered, total, pe, trust, tabs, ccy_sym, first_page_title=True):
    year = pe.year
    right = pen.w - (48 if tabs else 38)
    x_name, x_geo, x_val, x_pct = 44, right - 112, right - 46, right
    pages = []

    def header(y):
        pen.text(x_val, y, f"{pe.day} {pe:%B} {year}", "Helvetica", 6.4, "r")
        y -= 8.5
        pen.text(x_val, y, "Total", "Helvetica", 6.4, "r")
        pen.text(x_pct, y, "% of", "Helvetica", 6.4, "r")
        y -= 8
        pen.text(x_geo, y, "Geographic", "Helvetica", 6.4, "r")
        pen.text(x_val, y, "Valuation", "Helvetica", 6.4, "r")
        pen.text(x_pct, y, "Total", "Helvetica", 6.4, "r")
        y -= 8
        pen.text(x_name, y, "Investment", "Helvetica-Bold", 7.4, "l", NAVY)
        pen.text(x_geo, y, "Focus", "Helvetica", 6.4, "r")
        pen.text(x_val, y, f"{ccy_sym}'000", "Helvetica", 6.4, "r")
        pen.text(x_pct, y, "Portfolio", "Helvetica", 6.4, "r")
        pen.line(x_name, y - 3, x_pct, 0.5, NAVY)
        return y - 10

    def new_page(first):
        running(pen, "Strategic Report", year, tabs)
        y = pen.h - 72
        if first:
            pen.text(x_name, y - 24, "Portfolio", "Helvetica-Bold", 26, "l", NAVY)
            pen.text(x_name + tw("Portfolio ", "Helvetica-Bold", 26), y - 24, "Holdings", "Helvetica", 26, "l", NAVY)
            y -= 40
        pages.append(pen.n)
        return header(y)

    y = new_page(first_page_title)
    lines = []
    for label, g in ordered:
        lines.append(("head", label, None))
        lines += [("item", None, p) for p in g]
        s = sum(p.fv for p in g)
        lines.append(("total", f"Total {label}", (num_txt(s, 1000), f"{s / total * 100:.1f}")))
        lines.append(("gap", None, None))
    lines.append(("grand", "Total Portfolio", (num_txt(total, 1000), "100.0")))
    for kind, label, p in lines:
        need = ROW * (3 if kind == "head" else 1)
        if y - need < 60:
            report_footer(pen, trust, year, tabs)
            pen.next_page()
            y = new_page(False)
        if kind == "head":
            pen.text(x_name, y, label, "Helvetica-Bold", BODY, "l")
        elif kind == "item":
            pen.text(x_name, y, p.name, "Helvetica", BODY)
            pen.text(x_geo, y, p.geo, "Helvetica", BODY, "r")
            pen.text(x_val, y, p.cell, "Helvetica", BODY, "r")
            pen.text(x_pct, y, p.pct, "Helvetica", BODY, "r")
            p.page = pen.n
        elif kind in ("total", "grand"):
            pen.line(x_name, y + ROW - 1.6, x_pct, 0.35, NAVY)
            pen.text(x_name, y, label, "Helvetica-Bold", BODY, "l", NAVY)
            pen.text(x_val, y, p[0], "Helvetica-Bold", BODY, "r", NAVY)
            pen.text(x_pct, y, p[1], "Helvetica-Bold", BODY, "r", NAVY)
            if kind == "grand":
                pen.line(x_name, y - 2.2, x_pct, 0.35, NAVY)
        y -= ROW if kind != "gap" else ROW * 0.6
    report_footer(pen, trust, year, tabs)
    return pages


def highlights(pen, trust, pe, S, ccy_sym, tabs):
    running(pen, "Overview", pe.year, tabs)
    y = pen.h - 100
    pen.text(44, y, "Financial", "Helvetica-Bold", 24, "l", NAVY)
    pen.text(44 + tw("Financial ", "Helvetica-Bold", 24), y, "Highlights", "Helvetica", 24, "l", NAVY)
    y -= 40
    items = [("Net asset value total return", f"{S['tr']:.1f}%"),
             ("Net asset value per share", f"{S['navps']:.1f}p" if ccy_sym == "£" else f"€{S['navps'] / 100:.2f}"),
             ("Share price", f"{S['price']:.1f}p" if ccy_sym == "£" else f"€{S['price'] / 100:.2f}"),
             ("Total dividends for the year", f"{S['div']:.2f}p" if ccy_sym == "£" else f"€{S['div'] / 100:.3f}"),
             ("Realisations in the year", f"{ccy_sym}{S['real_m']:.1f}m"),
             ("New fund commitments", f"{ccy_sym}{S['commit_m']:.1f}m")]
    for k, (a, b) in enumerate(items):
        yy = y - k * 46
        pen.text(44, yy, b, "Helvetica-Bold", 20, "l", TEAL)
        pen.text(44, yy - 14, a, "Helvetica", 9)
        pen.line(44, yy - 22, 300, 0.3, (0.7, 0.7, 0.7))
    pen.text(330, y, "The figures above are alternative performance measures and are not prepared", "Helvetica", 7.5)
    pen.text(330, y - 10, "under International Financial Reporting Standards. See the Financial Report for the", "Helvetica", 7.5)
    pen.text(330, y - 20, "statement of financial position.", "Helvetica", 7.5)
    report_footer(pen, trust, pe.year, tabs)


def sofp(pen, trust, pe, S, ccy_sym, tabs, year):
    running(pen, "Financial Report", year, tabs)
    y = pen.h - 92
    pen.text(44, y, "Statement of Financial Position", "Helvetica-Bold", 16, "l", NAVY)
    pen.text(44, y - 16, f"As at {pe.day} {pe:%B} {pe.year}", "Helvetica", 9)
    xa, xb = pen.w - 190, pen.w - (60 if tabs else 50)
    y -= 46
    pen.text(xa, y, f"{pe.year}", "Helvetica-Bold", 8, "r")
    pen.text(xb, y, f"{pe.year - 1}", "Helvetica", 8, "r")
    y -= 10
    pen.text(xa, y, f"{ccy_sym}'000", "Helvetica-Bold", 8, "r")
    pen.text(xb, y, f"{ccy_sym}'000", "Helvetica", 8, "r")
    pen.line(44, y - 4, xb, 0.4)
    y -= 16
    n = lambda v: num_txt(v, 1000)
    rows = [("Non-current assets", None, None, "b"),
            ("Investments held at fair value through profit or loss", S["fv"], S["fv_py"], ""),
            ("Current assets", None, None, "b"), ("Other receivables", S["recv"], S["recv_py"], ""),
            ("Cash and cash equivalents", S["cash"], S["cash_py"], ""), ("", S["recv"] + S["cash"], S["recv_py"] + S["cash_py"], "s"),
            ("Current liabilities", None, None, "b"), ("Other payables", -S["pay"], -S["pay_py"], ""),
            ("Non-current liabilities", None, None, "b"), ("Revolving credit facility", -S["rcf"], -S["rcf_py"], ""),
            ("Net assets", S["na"], S["na_py"], "t"), ("Capital and reserves", None, None, "b"),
            ("Called-up share capital", S["sc"], S["sc"], ""), ("Share premium", S["sp"], S["sp"], ""),
            ("Capital reserve", S["cr"], S["cr_py"], ""), ("Revenue reserve", S["rr"], S["rr_py"], ""),
            ("Total equity attributable to shareholders", S["na"], S["na_py"], "t")]
    for label, a, b, k in rows:
        font = "Helvetica-Bold" if k in ("b", "t") else "Helvetica"
        if k in ("s", "t"):
            pen.line(xa - 50, y + 9, xb, 0.4)
        pen.text(44, y, label, font, 8.2)
        if a is not None:
            pen.text(xa, y, n(a), font, 8.2, "r")
            pen.text(xb, y, n(b), "Helvetica", 8.2, "r")
        if k == "t":
            pen.line(xa - 50, y - 3, xb, 0.4)
            pen.line(xa - 50, y - 4.5, xb, 0.4)
        y -= 15
    pen.text(44, y - 10, "The financial statements are prepared in accordance with UK-adopted international accounting standards.",
             "Helvetica-Oblique", 7.2)
    report_footer(pen, trust, year, tabs)


# ----------------------------------------------------------------------------
# Narrative
# ----------------------------------------------------------------------------
def pick_realisations(rng, ordered, ccy_sym, k):
    """Holdings whose partial realisation the review describes, with the gain stated in GBP/EUR millions."""
    cands = [p for _, g in ordered for p in g if p.fv >= 3_000_000]
    rng.shuffle(cands)
    out = []
    for p in cands[:k]:
        proceeds = rg(rng.uniform(1.5, 12) * 1e6, 100_000)
        mult = round(rng.uniform(1.3, 4.2), 1)
        cost = proceeds / mult
        gain = rg(proceeds - cost, 100_000)
        p.proceeds, p.multiple, p.irr = proceeds, mult, rng.randint(9, 48)
        p.realized = gain
        out.append(p)
    return out


def m(v, sym):
    return f"{sym}{v / 1e6:.1f}m"


FILLER = [
    "Distributions across the portfolio were weighted towards the second half, as exit markets reopened for "
    "high-quality assets and sponsors made greater use of continuation vehicles and partial sales.",
    "New commitments were concentrated on managers we have backed through more than one cycle, and the "
    "pipeline of co-investment opportunities alongside them remains healthy.",
    "Valuations were supported by earnings growth rather than multiple expansion, and leverage across the "
    "underlying companies stayed moderate by the standards of the last decade.",
    "Several managers returned to the fundraising market during the year; we re-upped where conviction in the "
    "team and strategy was highest and declined where terms moved against investors.",
    "The weighted average multiple of realisations over cost remained well ahead of the long-run average, "
    "confirming the uplift typically achieved at exit compared with the holding valuation.",
    "Foreign exchange movements reduced returns modestly over the year, as sterling strengthened against the "
    "euro and the dollar; the portfolio is not hedged and we do not expect that to change.",
    "Underlying portfolio companies grew revenue and earnings at a mid-teens rate on a weighted basis, with "
    "software, healthcare and business services the strongest contributors.",
    "Secondary market pricing for limited partnership interests improved through the year, narrowing the "
    "discount at which buyers were prepared to acquire high-quality buyout portfolios.",
    "Outstanding undrawn commitments are covered by cash, the revolving credit facility and expected "
    "distributions, and the overcommitment ratio remains within the range agreed with the Board.",
    "We continue to monitor the use of net asset value facilities by managers and favour those who use "
    "them sparingly and disclose them clearly to investors.",
]
UPLIFT = ["following a refinancing of its largest holding", "after strong trading across its portfolio",
          "reflecting the price agreed for a sale that completed after the year end",
          "as a listed holding rerated", "following a secondary transaction in a portfolio company"]


def review_paragraphs(rng, reals, exits, sym, pe, movers):
    paras = [("h", "Realisations")]
    tot = rg((sum(p.proceeds for p in reals) + sum(e[1] for e in exits)) * rng.uniform(1.6, 2.2), 100_000)
    paras.append(("p", f"Distributions in the year to {pe.day} {pe:%B} {pe.year} totalled {m(tot, sym)}, of which "
                       f"the largest are described below. " + FILLER[0]))
    paras.append(("p", FILLER[5] + " " + FILLER[6]))
    for k, p in enumerate(reals):
        verb = rng.choice(["returned", "distributed", "delivered proceeds of"])
        paras.append(("p", f"{p.name} {verb} {m(p.proceeds, sym)} from the partial sale of a portfolio company, "
                           f"achieving {p.multiple:.1f}x cost and a {p.irr}% IRR and realising a gain of "
                           f"{m(p.realized, sym)} over cost. The remaining interest is carried in the portfolio at "
                           f"{m(p.fv, sym)}."))
        if k % 2 == 1:
            paras.append(("p", FILLER[(k // 2 + 1) % len(FILLER)]))
    for name, proceeds, mult in exits:
        paras.append(("p", f"The final asset of {name} was sold during the year, returning {m(proceeds, sym)} "
                           f"({mult:.1f}x cost). The fund has now been fully realised and no longer appears in the "
                           f"portfolio."))
    paras.append(("h", "Valuation Changes"))
    paras.append(("p", FILLER[2] + " " + FILLER[3]))
    others = [p for p in movers if p not in reals]
    for k, p in enumerate(others):
        paras.append(("p", f"{p.name} was written up by {m(rg(p.fv * rng.uniform(0.08, 0.25), 100_000), sym)} "
                           f"{UPLIFT[k % len(UPLIFT)]}."))
    paras.append(("p", FILLER[4] + " " + FILLER[7]))
    paras.append(("p", FILLER[8] + " " + FILLER[9]))
    paras.append(("p", FILLER[1]))
    return paras


def two_column_prose(pen, paras, top, trust, pe, tabs):
    right = pen.w - (44 if tabs else 34)
    gutter = 16
    colw = (right - 44 - gutter) / 2
    xs = [44, 44 + colw + gutter]
    size, lead = 7.3, 9.6
    col, y = 0, top
    for kind, text in paras:
        from reportlab.lib.utils import simpleSplit
        lines = [text] if kind == "h" else simpleSplit(text, "Helvetica", size, colw)
        if kind == "h":
            y -= 4
        for ln in lines:
            if y < 60:
                col += 1
                y = top
                if col == 2:
                    report_footer(pen, trust, pe.year, tabs)
                    pen.next_page()
                    running(pen, "Strategic Report", pe.year, tabs)
                    col, y = 0, pen.h - 70
                    top = y
            if kind == "h":
                pen.text(xs[col], y, ln, "Helvetica-Bold", 9.4, "l", TEAL)
                y -= lead + 2
            else:
                pen.text(xs[col], y, ln, "Helvetica", size)
                y -= lead
        y -= 4
    report_footer(pen, trust, pe.year, tabs)


# ----------------------------------------------------------------------------
# Document + ground truth
# ----------------------------------------------------------------------------
def statements(rng, total):
    cash = rg(total * rng.uniform(0.01, 0.05), 1000)
    recv = rg(total * rng.uniform(0.001, 0.01), 1000)
    pay = rg(total * rng.uniform(0.002, 0.01), 1000)
    rcf = rg(total * rng.uniform(0.0, 0.08), 1000) if rng.random() < 0.6 else 0
    na = total + cash + recv - pay - rcf
    sc = rg(na * 0.02, 1000)
    sp = rg(na * 0.18, 1000)
    rr = rg(na * 0.03, 1000)
    cr = na - sc - sp - rr
    py = lambda v: rg(v * rng.uniform(0.85, 1.05), 1000)
    S = {"fv": total, "cash": cash, "recv": recv, "pay": pay, "rcf": rcf, "na": na, "sc": sc, "sp": sp, "rr": rr,
         "cr": cr, "fv_py": py(total), "cash_py": py(cash), "recv_py": py(recv), "pay_py": py(pay),
         "rcf_py": py(rcf) if rcf else 0}
    S["rr_py"] = py(rr)
    S["na_py"] = S["fv_py"] + S["cash_py"] + S["recv_py"] - S["pay_py"] - S["rcf_py"]
    S["cr_py"] = S["na_py"] - sc - sp - S["rr_py"]
    S.update(tr=rng.uniform(-3, 14), navps=rng.uniform(900, 2100), price=rng.uniform(600, 1700), div=rng.uniform(20, 40),
             real_m=total / 1e6 * rng.uniform(0.1, 0.2), commit_m=total / 1e6 * rng.uniform(0.05, 0.15))
    return S


def make_doc(spec: TrSpec, pdf_path: Path):
    ordered, total, rng = build(spec)
    trust, manager = random.Random(spec.seed + 1).choice(TRUSTS)
    pe = rng.choice([dt.date(2025, 12, 31), dt.date(2025, 2, 28), dt.date(2024, 12, 31)])
    ccy = spec.dims["currency"]
    sym = "£" if ccy == "GBP" else "€"
    tabs = "tabs" in spec.flags
    S = statements(rng, total)
    narrative = spec.dims["family"] == "narrative"
    reals, exits = [], []
    if narrative:
        reals = pick_realisations(rng, ordered, sym, 6)
        held = {p.name for _, g in ordered for p in g}
        exits = []
        while len(exits) < 2:
            name = f"{rng.choice(FUND_STEM)} Fund {rng.choice(ROMAN)}"
            if name not in held and all(name != e[0] for e in exits):
                exits.append((name, rg(rng.uniform(1, 6) * 1e6, 100_000), round(rng.uniform(1.4, 3.1), 1)))
        movers = sorted((p for _, g in ordered for p in g if p.fv >= 2_000_000), key=lambda p: p.name)[:5]
        paras = review_paragraphs(rng, reals, exits, sym, pe, movers)
    holding_pages: list = []

    def render(pen: Pen):
        holding_pages.clear()
        highlights(pen, trust, pe, S, sym, tabs)
        pen.next_page()
        if narrative:
            running(pen, "Strategic Report", pe.year, tabs)
            pen.text(44, pen.h - 92, "Manager's Review", "Helvetica-Bold", 20, "l", NAVY)
            two_column_prose(pen, paras, pen.h - 118, trust, pe, tabs)
            pen.next_page()
        holding_pages.extend(holdings_pages(pen, spec, ordered, total, pe, trust, tabs, sym))
        pen.next_page()
        sofp(pen, trust, pe, S, sym, tabs, pe.year)
        return pen.finish()

    n_pages = two_pass(render, pdf_path, A4, trust)
    holdings = []
    for _, g in ordered:
        for p in g:
            row = {"company_name": p.name, "instrument_type": p.instr, "geography": p.geo,
                   "fair_value": money(p.fv, p.cell)}
            if p.realized is not None:
                row["realized_gain_loss"] = money(p.realized, m(p.realized, sym))
            row["source"] = {"page": p.page}
            holdings.append(row)
    totals = {"soiPages": holding_pages, "totalFairValue": money(total, num_txt(total, 1000)),
              "totalPartnersCapital": money(S["na"], num_txt(S["na"], 1000))}
    visible = ["company_name", "instrument_type", "geography", "fair_value"] + (["realized_gain_loss"] if narrative else [])
    length = "long" if len(holding_pages) >= 4 else ("medium" if len(holding_pages) > 1 else "short")
    meta = {
        "doc_id": spec.doc_id, "pdf": f"{spec.doc_id}.pdf",
        "generator": "autodoc_etl/evals/synth/generate.py (trust_portfolio.py)", "seed": spec.seed, "task": spec.task,
        "dimensions": {**spec.dims, "length": length, "flags": sorted(spec.flags)},
        "edge_case": "", "units": 1000, "units_label": f"{sym}'000", "currency": ccy,
        "text_layer": not spec.dims["scanned"], "page_count": n_pages, "soi_page_count": len(holding_pages),
        "expected_row_count": len(holdings), "visible_fields": visible, "page_numbering": "1-based physical page index",
        "statements": {k: S[k] for k in ("fv", "cash", "recv", "pay", "rcf", "na")},
        "soi_group_subtotals": [{"group": label, "rows": len(g), "cost": 0, "fair_value": sum(p.fv for p in g)}
                                for label, g in ordered],
        "net_assets_label": "Net assets (IFRS statement of financial position)",
        "prose_realisations": [{"company_name": p.name, "proceeds": p.proceeds, "multiple": p.multiple,
                                "irr_pct": p.irr, "realized_gain_loss": p.realized} for p in reals],
        "prose_only_exits": [{"fund": n, "proceeds": pr, "multiple": mu} for n, pr, mu in exits],
    }
    fund_attrs = {"fund_name": trust, "general_partner": manager, "audit_firm": UK_AUDITORS[spec.seed % 2][0],
                  "accounting_method": "IFRS", "fund_type": "Fund of Funds", "period_end": pe.isoformat(),
                  "total_partners_capital": S["na"], "total_investments_fair_value": total,
                  "geography": "Europe", "fund_status": "active", "valuation_logic": "FairValue"}
    return {"holdings": {"holdings": holdings, "totals": totals}, "fund_attrs": fund_attrs, "meta": meta}, n_pages, len(holding_pages), len(holdings)
