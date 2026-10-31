"""Audited financial statements with a condensed schedule of investments, the way audit-firm illustrative statements
lay one out: a coloured (or ruled, in the serif variant) header band, hairline rules under every row, footnote
superscripts on names, "Other" aggregate rows, total labels that wrap with the cost embedded ("Total United States
domiciled (cost $142,172,000)"), % of net assets, fair value and unfunded commitments.

Axes layered on top: US GAAP or IFRS ("Portfolio statement", "Statement of financial position", "Net assets
attributable to holders of redeemable participating shares"), realised gains with exited positions, and multi-fund
documents (master-feeder with the feeder's own line or the look-through to the master's holdings as the target, and
umbrella statements where one named series is the target).
"""
from __future__ import annotations

import datetime as dt
import random
from dataclasses import dataclass, field
from pathlib import Path

from reportlab.lib.utils import simpleSplit

from pe_common import AUDITORS, GP_WORDS, LETTER, Pen, fund_name, money, num_txt, rg, tw, two_pass, wchoice

BAND = (0.0, 0.62, 0.86)
SERIF_RULE = (0, 0, 0)
HAIR = (0.55, 0.55, 0.55)
DOMICILE = [("United States", "United States domiciled"), ("Cayman Islands", "Cayman Islands domiciled"),
            ("Luxembourg", "Luxembourg domiciled"), ("United Kingdom", "United Kingdom domiciled")]
STRATS = ["Private equity—Buyout", "Private equity—Technology sector", "Private equity—Distressed investing",
          "Venture capital—Healthcare", "Real assets—Infrastructure", "Private credit—Direct lending"]
STRAT_CLS = {"Private equity—Buyout": "PE", "Private equity—Technology sector": "PE",
             "Private equity—Distressed investing": "PE", "Venture capital—Healthcare": "PE",
             "Real assets—Infrastructure": "IN", "Private credit—Direct lending": "AC"}
FOF_INSTR = "Investments in private investment companies"
DIRECT_INSTR = ["Common stocks", "Preferred stocks", "Senior secured loans", "Warrants"]
INDUSTRIES = ["Software", "Healthcare services", "Industrial products", "Consumer services", "Business services",
              "Financial services"]
COMPANY = ["Abbotsley", "Benthall", "Cawston", "Dinmore", "Elsing", "Fernhill", "Gisburn", "Hethel", "Ickwell",
           "Kexby", "Langtoft", "Melbury", "Nunburnholme", "Oxcombe", "Pilsdon", "Quenby", "Ripley Hythe", "Sandon",
           "Tibthorpe", "Uffcott", "Wansford", "Yelden", "Alconbury", "Bisley", "Coxwold", "Dalby", "Exelby",
           "Fulstow", "Glaisdale", "Hinton Parva"]
COMPANY_TAIL = [" Software, Inc.", " Health Partners, LLC", " Industries Corp.", " Holdings, Inc.", " Services Group, LLC",
                " Analytics, Inc.", " Manufacturing Co."]
FOOTNOTES = ["See Note 4 for the Fund's proportionate share of underlying investments exceeding 5% of net assets.",
             "Investment objective is to invest in late-stage private companies.",
             "Information about the investee fund's portfolio is not available.",
             "Investment objective is to obtain capital appreciation by investing in early- to mid-stage companies.",
             "Investment fully realized during the year; fair value is nil.",
             "Non-income producing."]
SERIES = ["Series A", "Series B", "Series C"]
UMBRELLA_NAMES = ["Kestrelmoor Private Markets Trust", "Fallowmere Alternatives ICAV", "Sablewood Private Equity Series LLC"]
FEEDER_PAIRS = [("Brackenridge Offshore Feeder Fund, Ltd.", "Brackenridge Master Fund, L.P."),
                ("Ottercombe Partners (Onshore) Feeder, L.P.", "Ottercombe Master Partners, L.P."),
                ("Silverdale Access Feeder Fund, L.P.", "Silverdale Global Master Fund, L.P.")]


@dataclass
class AuSpec:
    doc_id: str
    dims: dict
    flags: set
    seed: int
    rows: int
    task: dict = field(default_factory=lambda: {"target": "holdings"})


@dataclass
class H:
    name: str
    instr: str
    group: tuple  # (domicile or country, strategy or industry)
    cost: int
    fv: int
    unfunded: int = 0
    realized: int = 0
    marks: str = ""
    other: bool = False
    exited: bool = False
    page: int = 0
    cells: dict = field(default_factory=dict)


def make_au_specs(seed: int) -> list[AuSpec]:
    base = seed * 100000 + 8000

    def D(kind, acct, gains, multi, scanned, look="kpmg", numfmt=None):
        return {"family": "audited", "style": "condensed_" + look, "fund_type": kind, "accounting": acct,
                "gains": gains, "multi_fund": multi, "target": "holdings", "scanned": scanned,
                "numfmt": numfmt or ("dollars_full" if acct == "us_gaap" else "eur_thousands")}

    rows = [
        ("au-01-text-gaap-fof", D("fof", "us_gaap", "unrealized", "single", False), {"footnotes", "unfunded"}, 30),
        ("au-02-text-gaap-direct-realized", D("buyout", "us_gaap", "realized", "single", False, "serif"),
         {"footnotes", "realized_col", "cost_col"}, 60),
        ("au-03-scan-ifrs-fof", D("fof", "ifrs", "unrealized", "single", True), {"unfunded", "cost_col"}, 40),
        ("au-04-text-feeder-line", D("buyout", "us_gaap", "unrealized", "feeder_line", False, "serif"),
         {"cost_col", "footnotes"}, 70),
        ("au-05-text-feeder-lookthrough", D("fof", "us_gaap", "unrealized", "look_through", False),
         {"unfunded", "footnotes"}, 36),
        ("au-06-scan-umbrella-ifrs-realized", D("fof", "ifrs", "realized", "umbrella", True),
         {"cost_col", "realized_col"}, 24),
        ("au-07-text-umbrella-gaap", D("buyout", "us_gaap", "unrealized", "umbrella", False, "serif"),
         {"cost_col", "footnotes"}, 30),
        ("au-08-scan-feeder-lookthrough-ifrs", D("fof", "ifrs", "unrealized", "look_through", True, "serif"),
         {"cost_col", "unfunded"}, 30),
        ("au-09-text-ifrs-feeder-line-realized", D("buyout", "ifrs", "realized", "feeder_line", False),
         {"cost_col", "realized_col"}, 50),
        ("au-10-text-gaap-fof-realized-long", D("fof", "us_gaap", "realized", "single", False, "serif"),
         {"cost_col", "realized_col", "footnotes", "unfunded"}, 150),
    ]
    return [AuSpec(i, d, f, base + k, n) for k, (i, d, f, n) in enumerate(rows)]


# ----------------------------------------------------------------------------
# Data
# ----------------------------------------------------------------------------
def build_holdings(rng, spec, n, g, used):
    fof = spec.dims["fund_type"] == "fof"
    realized = "realized_col" in spec.flags
    out = []
    if fof:
        doms = rng.sample(DOMICILE[:3], 2) if n < 40 else DOMICILE[:3]
        doms.sort(key=lambda d: DOMICILE.index(d))
        for dom in doms:
            strats = rng.sample(STRATS, rng.randint(2, 4 if n >= 40 else 3))
            for strat in strats:
                k = max(1, int(n / len(doms) / len(strats) + rng.uniform(-1.5, 1.5)))
                for _ in range(k):
                    out.append(_fof_holding(rng, used, FOF_INSTR, (dom[1], strat), g, realized, dom[0]))
                if rng.random() < 0.6:
                    h = _fof_holding(rng, used, FOF_INSTR, (dom[1], strat), g, False, dom[0])
                    h.marks = ""
                    h.name, h.other, h.unfunded = "Other", True, rg(h.unfunded * 0.3, g) if h.unfunded else 0
                    h.fv = rg(h.fv * 0.12, g) or g
                    while any(o.other and o.fv == h.fv for o in out):
                        h.fv += g
                    h.cost = rg(h.fv * rng.uniform(0.7, 1.1), g)
                    out.append(h)
    else:
        for instr in DIRECT_INSTR[: 3 if n < 50 else 4]:
            for ind in rng.sample(INDUSTRIES, rng.randint(2, 4)):
                for _ in range(max(1, int(n / 12 + rng.uniform(-2, 2)))):
                    out.append(_direct_holding(rng, used, instr, ("United States", ind), g, realized))
    return out


def _fof_holding(rng, used, instr, group, g, realized, dom):
    nm = fund_name(rng, STRAT_CLS[group[1]], used, lp=True)
    if dom == "Cayman Islands" and not nm.endswith("L.P."):
        nm += ", Ltd."
    size = rng.lognormvariate(16.4, 0.9)
    fv = rg(size, g)
    cost = rg(fv * rng.uniform(0.55, 1.15), g)
    h = H(nm, instr, group, cost, fv, unfunded=rg(fv * rng.uniform(0, 0.6), g) if rng.random() < 0.7 else 0)
    if rng.random() < 0.3:
        h.marks = "".join(f"({k})" for k in sorted(rng.sample([1, 2, 3, 4], rng.randint(1, 2))))
    if realized:
        h.realized = rg(cost * rng.uniform(-0.1, 0.5), g) if rng.random() < 0.5 else 0
        if rng.random() < 0.12:
            h.exited, h.fv, h.cost, h.unfunded, h.marks = True, 0, 0, 0, "(5)"
            h.realized = rg(size * rng.uniform(0.05, 0.6), g)
    return h


def _direct_holding(rng, used, instr, group, g, realized):
    for _ in range(200):
        nm = rng.choice(COMPANY) + rng.choice(COMPANY_TAIL)
        if (nm, instr) not in used:
            break
    used.add((nm, instr))
    fv = rg(rng.lognormvariate(15.6, 1.0), g)
    cost = rg(fv * rng.uniform(0.5, 1.3), g)
    if instr == "Warrants":
        cost, fv = 0, rg(fv * 0.05, g)
    h = H(nm, instr, group, cost, fv)
    if realized and rng.random() < 0.35:
        h.realized = rg(cost * rng.uniform(-0.3, 0.9), g)
        if rng.random() < 0.3:
            h.exited, h.fv, h.cost, h.marks = True, 0, 0, "(5)"
    elif rng.random() < 0.15:
        h.marks = "(6)"
    return h


# ----------------------------------------------------------------------------
# Formatting
# ----------------------------------------------------------------------------
@dataclass
class Fmt:
    div: int
    dollar: str  # "$" for GAAP full dollars, "" for IFRS thousands

    def amt(self, v, first=False):
        s = num_txt(v, self.div, "—")
        return f"{self.dollar}{s}" if first and self.dollar and s != "—" else s

    def cost_label(self, v):
        return f"{self.dollar}{num_txt(v, self.div, '—')}"


def pct(v, na, first=False):
    s = f"{v / na * 100:.1f}" if na else "—"
    if s in ("0.0", "-0.0"):
        return "—"
    return s + "%" if first else s


# ----------------------------------------------------------------------------
# Schedule layout
# ----------------------------------------------------------------------------
@dataclass
class Ln:
    kind: str  # title | head | sub | item | total | grand | gap
    label: str
    cells: dict = field(default_factory=dict)
    h: H | None = None
    indent: int = 0


def columns(spec):
    cols = [("pct", ["Percentage", "of net", "assets"])]
    if "cost_col" in spec.flags:
        cols.append(("cost", ["Cost"]))
    cols.append(("fv", ["Fair value"]))
    if "unfunded" in spec.flags:
        cols.append(("unfunded", ["Unfunded", "commitments"]))
    if "realized_col" in spec.flags:
        cols.append(("realized", ["Realized gain", "(loss)"]))
    return cols


def schedule_lines(spec, hs, fm, na, ifrs):
    """Lines of one fund's schedule. Total labels carry the cost when the schedule has no cost column."""
    has_cost = "cost_col" in spec.flags
    lines: list[Ln] = []
    first = [True]

    def cells(rows, grand=False, item=None):
        cost = sum(h.cost for h in rows)
        fv = sum(h.fv for h in rows)
        f = first[0] or grand
        c = {"pct": pct(fv, na, f), "fv": fm.amt(fv, f), "cost": fm.amt(cost, f),
             "unfunded": fm.amt(sum(h.unfunded for h in rows), f), "realized": fm.amt(sum(h.realized for h in rows), f)}
        if item is not None:
            first[0] = False
        return c

    instr_groups: dict = {}
    for h in hs:
        instr_groups.setdefault(h.instr, {}).setdefault(h.group[0], {}).setdefault(h.group[1], []).append(h)
    fof = spec.dims["fund_type"] == "fof"
    for instr, by_top in instr_groups.items():
        head = (f"Financial assets at fair value through profit or loss—{instr.lower()}" if ifrs
                else f"{instr}, at fair value")
        lines.append(Ln("head", head))
        for top, by_sub in by_top.items():
            if top:
                lines.append(Ln("sub", top if fof else f"{top}—{instr.lower()}"))
            top_rows = []
            for sub, rows in by_sub.items():
                if sub:
                    lines.append(Ln("sub", sub, indent=0))
                for h in rows:
                    h.cells = cells([h], item=h)
                    lines.append(Ln("item", h.name, h.cells, h, indent=1))
                top_rows += rows
            if not top:
                continue
            cost = sum(h.cost for h in top_rows)
            label = f"Total {top}" + ("" if has_cost else f" (cost {fm.cost_label(cost)})")
            lines.append(Ln("total", label, cells(top_rows)))
        lines.append(Ln("gap", ""))
    cost = sum(h.cost for h in hs)
    if ifrs:
        label = "Total financial assets at fair value through profit or loss"
    else:
        label = "Total investments" + (" in private investment companies" if fof else "") + ", at fair value"
    if not has_cost:
        label += f" (cost {fm.cost_label(cost)})"
    lines.append(Ln("grand", label, cells(hs, grand=True)))
    return lines


class Book:
    """Shared drawing for every page of an audited statement set."""

    def __init__(self, spec, pen: Pen, fm: Fmt, pe: dt.date, ifrs: bool, auditor):
        self.spec, self.pen, self.fm, self.pe, self.ifrs, self.auditor = spec, pen, fm, pe, ifrs, auditor
        serif = spec.dims["style"] == "condensed_serif"
        self.serif = serif
        self.F = "Times-Roman" if serif else "Helvetica"
        self.FB = "Times-Bold" if serif else "Helvetica-Bold"
        self.FI = "Times-Italic" if serif else "Helvetica-Oblique"
        self.body = 8.6 if serif else 7.8
        self.row = 13.2 if serif else 12.6

    def title(self, entity, statement, sub=None):
        p = self.pen
        y = p.h - 64
        if self.serif:
            for k, s in enumerate([entity, statement, f"{self.pe:%B} {self.pe.day}, {self.pe.year}"]):
                p.text(p.w / 2, y - k * 13, s, self.FB if k < 2 else self.F, 11 if k == 0 else 10, "c")
            y -= 3 * 13
        else:
            p.text(72, y, entity, "Helvetica-Bold", 13)
            p.text(72, y - 15, statement, "Helvetica", 10.5, "l", BAND)
            p.text(72, y - 33, f"{self.pe:%B} {self.pe.day}, {self.pe.year}", "Helvetica", 12)
            y -= 40
        if sub:
            p.text(72 if not self.serif else p.w / 2, y - 6, sub, self.FI, 8.5, "l" if not self.serif else "c")
            y -= 12
        return y - 12

    def footer(self):
        p = self.pen
        p.text(72, 40, "See accompanying notes to the financial statements.", self.F, 7.5)
        p.text(p.w - 72, 40, str(p.n), self.FB, 8, "r")

    def new_page(self):
        self.footer()
        self.pen.next_page()


def draw_schedule(book: Book, entity, lines, cols, statement, units_note):
    """Paginate and draw one schedule. Returns the pages it used and stamps each holding's page."""
    p, F, FB, body, row = book.pen, book.F, book.FB, book.body, book.row
    left, right = 72, p.w - 60
    colw = 64
    xs = [right - colw * (len(cols) - 1 - k) for k in range(len(cols))]
    name_w = xs[0] - colw - left - 6
    pages = []

    def header(y, cont):
        pages.append(p.n)
        nlines = max(len(h) for _, h in cols)
        hh = nlines * (body + 1.8) + 8
        if book.serif:
            p.line(left, y + 2, right, 0.8)
            p.line(left, y - hh, right, 0.5)
            color = (0, 0, 0)
        else:
            p.rect(left - 4, y - hh, right - left + 8, hh + 2, BAND)
            color = (1, 1, 1)
        for (key, head), x in zip(cols, xs):
            for k, s in enumerate(reversed(head)):
                p.text(x, y - hh + 4 + k * (body + 1.8), s, FB, body - 0.4, "r", color)
        if units_note:
            p.text(left, y - hh + 4, units_note, book.FI, body - 0.6)
        return y - hh - row

    def start(cont):
        y = book.title(entity, statement + (" (continued)" if cont else ""))
        return header(y, cont)

    y = start(False)
    for L in lines:
        label_lines = simpleSplit(L.label, FB if L.kind in ("total", "grand") else F, body, name_w - 12 * L.indent) or [""]
        need = row * len(label_lines) + (row if L.kind == "head" else 0)
        if y - need < 70:
            book.new_page()
            y = start(True)
        if L.kind == "gap":
            y -= row * 0.5
            continue
        font = FB if L.kind in ("head", "sub", "total", "grand") else F
        x = left + 12 * L.indent
        if L.kind == "head":
            y -= 2
        ytext = y
        for k, s in enumerate(label_lines):
            p.text(x, y - k * row, s, font, body)
            if k == len(label_lines) - 1 and L.h is not None and L.h.marks:
                p.text(x + tw(s, font, body) + 0.8, y - k * row + 3, L.h.marks, F, body * 0.62)
        ynum = y - (len(label_lines) - 1) * row / 2
        for (key, _), cx in zip(cols, xs):
            if key in L.cells:
                p.text(cx, ynum, L.cells[key], FB if L.kind in ("total", "grand") else F, body, "r")
        if L.h is not None:
            L.h.page = p.n
        y -= row * len(label_lines)
        if L.kind in ("item", "sub", "total", "head"):
            p.line(left if L.kind != "item" else x, y + row - 3.2, right, 0.25, HAIR)
        if L.kind == "grand":
            p.line(left, y + row - 3.2, right, 0.6, (0, 0, 0))
    notes = [f"({k + 1}) {s}" for k, s in enumerate(FOOTNOTES) if any(f"({k + 1})" in (L.h.marks if L.h else "") for L in lines)]
    y -= 6
    for s in notes:
        for ln in simpleSplit(s, F, body - 1, right - left):
            if y < 70:
                book.new_page()
                y = p.h - 80
            p.text(left, y, ln, F, body - 1)
            y -= body + 2
    book.footer()
    return pages


def balance_sheet(book: Book, entity, S, columns_=None):
    """Statement of assets and liabilities (GAAP) or financial position (IFRS). One column per fund on umbrella docs."""
    p, F, FB, body = book.pen, book.F, book.FB, book.body + 0.6
    ifrs = book.ifrs
    statement = "Statement of Financial Position" if ifrs else "Statement of Assets and Liabilities"
    if columns_ is not None:
        statement = ("Combining " if not ifrs else "Combined ") + statement
    y = book.title(entity, statement)
    funds = columns_ or [("", S)]
    if columns_ is not None:
        funds = funds + [("Combined", {k: sum(f[1][k] for f in columns_) for k in columns_[0][1]})]
    colw = 74 if len(funds) > 1 else 90
    right = p.w - 60
    xs = [right - colw * (len(funds) - 1 - k) for k in range(len(funds))]
    for (label, _), x in zip(funds, xs):
        for k, part in enumerate(reversed(simpleSplit(label, FB, body - 1, colw - 6))):
            p.text(x, y + k * (body + 1), part, FB, body - 1, "r")
    if ifrs:
        p.text(72, y, "(Expressed in thousands of euro)", book.FI, body - 1)
    y -= 16
    fm = book.fm
    na_label = ("Net assets attributable to holders of redeemable participating shares" if ifrs
                else "Total partners' capital (net assets)")
    rows = [("Assets", None, "b"),
            ("Financial assets at fair value through profit or loss" if ifrs else "Investments, at fair value", "fv", ""),
            ("Cash and cash equivalents", "cash", ""), ("Receivable for investments sold" if not ifrs else "Other receivables", "recv", ""),
            ("Total assets", "assets", "s"), ("Liabilities", None, "b"),
            ("Management fee payable", "fee", ""), ("Accrued expenses and other liabilities", "acc", ""),
            ("Total liabilities", "liab", "s"), (na_label, "na", "t")]
    for label, key, k in rows:
        font = FB if k in ("b", "t", "s") else F
        lines = simpleSplit(label, font, body, xs[0] - colw - 72)
        for j, ln in enumerate(lines):
            p.text(72, y - j * 12, ln, font, body)
        if key:
            yn = y - (len(lines) - 1) * 12
            for (_, s), x in zip(funds, xs):
                p.text(x, yn, fm.amt(s[key], first=k in ("t",) or key == "fv"), font, body, "r")
            if k in ("s", "t"):
                p.line(xs[0] - colw + 10, y + 10, right, 0.4)
            if k == "t":
                p.line(xs[0] - colw + 10, yn - 3, right, 0.4)
                p.line(xs[0] - colw + 10, yn - 4.6, right, 0.4)
        y -= 12 * len(lines) + 3
    if ifrs:
        p.text(72, y - 10, "Prepared in accordance with International Financial Reporting Standards as adopted by the EU.",
               book.FI, 7.5)
    book.footer()


def statements(rng, hs, g):
    fv = sum(h.fv for h in hs)
    S = {"fv": fv, "cash": rg(fv * rng.uniform(0.01, 0.06), g), "recv": rg(fv * rng.uniform(0, 0.01), g),
         "fee": rg(fv * rng.uniform(0.002, 0.005), g), "acc": rg(fv * rng.uniform(0.0005, 0.002), g)}
    S["assets"] = S["fv"] + S["cash"] + S["recv"]
    S["liab"] = S["fee"] + S["acc"]
    S["na"] = S["assets"] - S["liab"]
    return S


def notes_page(book: Book, paras):
    p = book.pen
    y = p.h - 70
    p.text(72, y, "Notes to Financial Statements", book.FB, 11)
    y -= 20
    for head, text in paras:
        p.text(72, y, head, book.FB, 8.8)
        y -= 12
        for ln in simpleSplit(text, book.F, 8.4, p.w - 144):
            p.text(72, y, ln, book.F, 8.4)
            y -= 11
        y -= 6
    book.footer()


def auditor_page(book: Book, entities):
    p = book.pen
    y = p.h - 80
    p.text(p.w / 2, y, "Independent Auditors' Report", book.FB, 12, "c")
    y -= 26
    who = " and ".join(entities)
    framework = ("International Financial Reporting Standards as adopted by the European Union" if book.ifrs
                 else "U.S. generally accepted accounting principles")
    text = (f"To the Partners and Board of Directors of {who}: We have audited the financial statements, which comprise "
            f"the statement of {'financial position' if book.ifrs else 'assets and liabilities'}, including the "
            f"{'portfolio statement' if book.ifrs else 'condensed schedule of investments'}, as of "
            f"{book.pe:%B} {book.pe.day}, {book.pe.year}, and the related statements of operations, changes in net "
            f"assets and cash flows for the year then ended. In our opinion, the financial statements present fairly, "
            f"in all material respects, the financial position as of {book.pe:%B} {book.pe.day}, {book.pe.year} in "
            f"accordance with {framework}.")
    for ln in simpleSplit(text, book.F, 9, p.w - 144):
        p.text(72, y, ln, book.F, 9)
        y -= 12.5
    y -= 30
    p.text(72, y, book.auditor[0], book.FI, 9.5)
    p.text(72, y - 13, book.auditor[1], book.F, 9)
    p.text(72, y - 26, f"{dt.date(book.pe.year + 1, 3, 20):%B} 20, {book.pe.year + 1}", book.F, 9)
    book.footer()


# ----------------------------------------------------------------------------
# Document assembly
# ----------------------------------------------------------------------------
def make_doc(spec: AuSpec, pdf_path: Path):
    rng = random.Random(spec.seed)
    ifrs = spec.dims["accounting"] == "ifrs"
    fm = Fmt(1000, "") if ifrs else Fmt(1, "$")
    g = 1000
    pe = rng.choice([dt.date(2024, 12, 31), dt.date(2025, 12, 31), dt.date(2025, 3, 31)])
    auditor = rng.choice(AUDITORS)
    used: set = set()
    multi = spec.dims["multi_fund"]
    cols = columns(spec)
    units_note = "(Expressed in thousands of euro)" if ifrs else None
    statement = "Portfolio Statement" if ifrs else "Condensed Schedule of Investments"

    if multi in ("feeder_line", "look_through"):
        feeder, master = rng.choice(FEEDER_PAIRS)
        if ifrs:
            feeder = feeder.replace(", L.P.", " ICAV").replace(", Ltd.", " ICAV")
        mh = build_holdings(rng, spec, spec.rows, g, used)
        mS = statements(rng, mh, g)
        share = round(rng.uniform(0.35, 0.8), 4)
        line_fv = rg(mS["na"] * share, g)
        line_cost = rg(line_fv * rng.uniform(0.7, 0.95), g)
        fh = [H(master, "Investment in master fund", ("", ""), line_cost, line_fv)]
        fS = statements(rng, fh, g)
        funds = [(feeder, fh, fS, "feeder"), (master, mh, mS, "master")]
    elif multi == "umbrella":
        umbrella = rng.choice(UMBRELLA_NAMES)
        funds = []
        for s in SERIES:
            hs = build_holdings(rng, spec, max(8, int(spec.rows * rng.uniform(0.7, 1.3))), g, used)
            funds.append((f"{umbrella}—{s}", hs, statements(rng, hs, g), s))
    else:
        name = fund_name(rng, "PE", used, lp=True)
        if spec.dims["fund_type"] == "fof":
            name = f"{rng.choice(GP_WORDS)} Private Markets Fund, L.P."
        hs = build_holdings(rng, spec, spec.rows, g, used)
        funds = [(name, hs, statements(rng, hs, g), "single")]
    if ifrs:
        funds = [(n.replace(", L.P.", " plc") if role == "single" else n, hs, S, role) for n, hs, S, role in funds]
    target_role = {"feeder_line": "feeder", "look_through": "master", "umbrella": SERIES[1]}.get(multi, "single")
    target = next(n for n, _, _, role in funds if role == target_role)
    sched_lines = {n: schedule_lines(spec, hs, fm, S["na"], ifrs) for n, hs, S, _ in funds}
    feeder_cols = [c for c in cols if c[0] in ("pct", "cost", "fv")]
    if not any(c[0] == "cost" for c in feeder_cols):
        feeder_cols.insert(1, ("cost", ["Cost"]))
    pages_of: dict = {}

    def render(pen: Pen):
        pages_of.clear()
        book = Book(spec, pen, fm, pe, ifrs, auditor)
        auditor_page(book, [n for n, _, _, role in funds if role != "master"] or [funds[0][0]])
        pen.next_page()
        if multi == "umbrella":
            balance_sheet(book, funds[0][0].split("—")[0], None, [(n.split("—")[1], S) for n, _, S, _ in funds])
            pen.next_page()
            for k, (n, hs, S, role) in enumerate(funds):
                pages_of[n] = draw_schedule(book, n, sched_lines[n], cols, statement, units_note)
                pen.next_page()
            notes_page(book, umbrella_notes(funds, ifrs))
        else:
            for k, (n, hs, S, role) in enumerate(funds):
                balance_sheet(book, n, S)
                pen.next_page()
                c = feeder_cols if role == "feeder" else cols
                lines = schedule_lines(AuSpec(spec.doc_id, spec.dims, spec.flags | {"cost_col"}, spec.seed, 0), hs, fm,
                                       S["na"], ifrs) if role == "feeder" else sched_lines[n]
                if role == "feeder":
                    sched_lines[n] = lines
                pages_of[n] = draw_schedule(book, n, lines, c, statement, units_note)
                pen.next_page()
                if role == "feeder":
                    notes_page(book, feeder_notes(n, funds[1][0], share, ifrs))
                    pen.next_page()
            notes_page(book, generic_notes(ifrs))
        return pen.finish()

    total_pages = two_pass(render, pdf_path, LETTER, target)
    tname, ths, tS, trole = next(f for f in funds if f[0] == target)
    lines = sched_lines[tname]
    grand = lines[-1]
    holdings = []
    realized = "realized_col" in spec.flags and trole != "feeder"
    for h in ths:
        row = {"company_name": h.name, "instrument_type": h.instr}
        has_cost = "cost_col" in spec.flags or trole == "feeder"
        if has_cost:
            row["total_cost"] = money(h.cost, h.cells["cost"])
        row["fair_value"] = money(h.fv, h.cells["fv"])
        if realized:
            row["realized_gain_loss"] = money(h.realized, h.cells["realized"])
        row["source"] = {"page": h.page}
        holdings.append(row)
    has_cost = "cost_col" in spec.flags or trole == "feeder"
    tc = sum(h.cost for h in ths)
    totals = {"soiPages": pages_of[tname],
              "totalCost": money(tc, grand.cells["cost"] if has_cost else fm.cost_label(tc)),
              "totalFairValue": money(sum(h.fv for h in ths), grand.cells["fv"]),
              "totalPartnersCapital": money(tS["na"], fm.amt(tS["na"], True))}
    task = {"target": "holdings"}
    if multi in ("feeder_line", "umbrella"):
        task["fund"] = tname
    if multi == "look_through":
        task["fund"] = next(n for n, _, _, role in funds if role == "feeder")
        task["look_through"] = True
    visible = ["company_name", "instrument_type", "fair_value"] + (["total_cost"] if has_cost else []) + (
        ["realized_gain_loss"] if realized else [])
    nlen = len(pages_of[tname])
    meta = {
        "doc_id": spec.doc_id, "pdf": f"{spec.doc_id}.pdf", "generator": "autodoc_etl/evals/synth/generate.py (audited.py)",
        "seed": spec.seed, "task": task,
        "dimensions": {**spec.dims, "length": "long" if nlen >= 4 else ("medium" if nlen > 1 else "short"),
                       "hierarchy": "domicile_strategy" if spec.dims["fund_type"] == "fof" else "type_industry",
                       "flags": sorted(spec.flags)},
        "edge_case": "", "units": fm.div, "units_label": "euro thousands" if ifrs else "dollars",
        "currency": "EUR" if ifrs else "USD", "text_layer": not spec.dims["scanned"], "page_count": total_pages,
        "soi_page_count": nlen, "expected_row_count": len(holdings), "visible_fields": visible,
        "page_numbering": "1-based physical page index",
        "statements": {k: tS[k] for k in ("fv", "cash", "recv", "assets", "liab", "na")},
        "net_assets_label": ("Net assets attributable to holders of redeemable participating shares" if ifrs
                             else "Total partners' capital (net assets)"),
        "funds_in_document": [{"name": n, "role": role, "soi_pages": pages_of[n], "rows": len(hs), "net_assets": S["na"],
                               "total_fair_value": S["fv"]} for n, hs, S, role in funds],
        "unfunded_commitments": [h.unfunded for h in ths] if "unfunded" in spec.flags else None,
        "other_rows": sum(h.other for h in ths), "exited_rows": sum(h.exited for h in ths),
    }
    if multi in ("feeder_line", "look_through"):
        meta["feeder_share_of_master"] = share
    fund_attrs = {"fund_name": tname, "general_partner": tname.split()[0] + " GP, LLC", "audit_firm": auditor[0],
                  "accounting_method": "IFRS" if ifrs else "U.S. GAAP",
                  "fund_type": "Fund of Funds" if spec.dims["fund_type"] == "fof" else "Private Equity",
                  "period_end": pe.isoformat(), "total_partners_capital": tS["na"],
                  "total_investments_fair_value": tS["fv"], "geography": "United States", "fund_status": "active",
                  "valuation_logic": "FairValue"}
    return {"holdings": {"holdings": holdings, "totals": totals}, "fund_attrs": fund_attrs, "meta": meta}, total_pages, nlen, len(holdings)


def generic_notes(ifrs):
    return [("1. Organization", "The Fund is a closed-ended investment entity. It applies the investment company "
             "accounting and reporting guidance and measures its investments at fair value." if not ifrs else
             "The Fund is an investment entity under IFRS 10 and measures its subsidiaries and investments at fair "
             "value through profit or loss rather than consolidating them."),
            ("2. Fair value measurement", "Investments in private investment companies are measured using net asset "
             "value per share as a practical expedient and are not categorised in the fair value hierarchy. Direct "
             "investments are Level 3 and are valued using market comparables and discounted cash flows."),
            ("3. Commitments", "Unfunded commitments to investee funds are shown in the schedule of investments and "
             "may be called at any time during each investee fund's investment period.")]


def feeder_notes(feeder, master, share, ifrs):
    return [("1. Organization and master-feeder structure",
             f"{feeder} (the Feeder) invests substantially all of its assets in {master} (the Master Fund), which has "
             f"the same investment objective. At period end the Feeder owned {share * 100:.2f}% of the Master Fund's "
             f"net assets. The Master Fund's financial statements, including its "
             f"{'portfolio statement' if ifrs else 'condensed schedule of investments'}, are attached and should be "
             f"read with the Feeder's financial statements."),
            ("2. Investment in the Master Fund", "The Feeder records its investment in the Master Fund at fair value, "
             "which is its proportionate interest in the Master Fund's net assets. The Feeder's share of the Master "
             "Fund's income, expenses and gains is allocated monthly.")]


def umbrella_notes(funds, ifrs):
    names = ", ".join(n.split("—")[1] for n, _, _, _ in funds)
    return [("1. Organization", f"{funds[0][0].split('—')[0]} is an umbrella entity with segregated liability between "
             f"its series ({names}). Each series has its own investment portfolio, presented in its own schedule. The "
             f"combined amounts are presented for information only."),
            ("2. Basis of presentation", "Prepared under IFRS." if ifrs else "Prepared under U.S. GAAP (ASC 946).")]
