# /// script
# requires-python = ">=3.11"
# dependencies = ["reportlab>=4.0", "pymupdf>=1.24", "pillow>=10"]
# ///
"""Synthetic private-fund financial statement corpus with exact ground truth.

    uv run generate.py --out corpus/ --seed 0        # also writes gt/ next to corpus/

Every PDF is rendered from the same data model that produces the ground truth;
nothing is parsed back from a PDF. All entities are fictitious.
"""
from __future__ import annotations

import argparse
import datetime as dt
import io
import itertools
import json
import math
import random
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path

import audited
import dense_cn
import lp_schedule
import trust_portfolio
from reportlab.lib.utils import simpleSplit
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas

FOOTER = "SYNTHETIC TEST DOCUMENT"

# ----------------------------------------------------------------------------
# Dimensions
# ----------------------------------------------------------------------------
DIMS = {
    "style": ["classic_serif", "modern_sans", "wide_typewriter", "boxed_grid"],
    "hierarchy": ["geo_sector", "sector", "flat", "asset_class"],
    "numfmt": ["dollars_plain", "dollars_first", "thousands", "millions"],
    "length": ["short", "medium", "long"],
    "fund_type": ["buyout", "venture", "credit", "fof"],
    "extras": ["none", "multicurrency", "footnotes"],
}
LENGTH_PAGES = {"short": (1, 1), "medium": (2, 4), "long": (6, 99)}


def _pairwise_once(rng: random.Random) -> list[dict]:
    keys = list(DIMS)
    uncovered = {
        ((a, va), (b, vb))
        for a, b in itertools.combinations(keys, 2)
        for va in DIMS[a]
        for vb in DIMS[b]
    }
    rows = []
    while uncovered:
        best, best_gain = None, -1
        for _ in range(400):
            cand = {k: rng.choice(DIMS[k]) for k in keys}
            gain = sum(
                ((a, cand[a]), (b, cand[b])) in uncovered
                for a, b in itertools.combinations(keys, 2)
            )
            if gain > best_gain:
                best, best_gain = cand, gain
        rows.append(best)
        for a, b in itertools.combinations(keys, 2):
            uncovered.discard(((a, best[a]), (b, best[b])))
    return rows


def pairwise(rng: random.Random) -> list[dict]:
    """All-pairs coverage of DIMS; best of several greedy restarts."""
    return min((_pairwise_once(rng) for _ in range(12)), key=len)


# ----------------------------------------------------------------------------
# Styles
# ----------------------------------------------------------------------------
LETTER, A4 = (612.0, 792.0), (595.0, 842.0)


@dataclass(frozen=True)
class Style:
    key: str
    font: str
    bold: str
    ital: str
    size: float
    pagesize: tuple
    soi_landscape: bool
    header_kind: str
    rules: bool
    zebra: bool
    grid: bool
    leaders: bool
    cols: tuple
    pct_in_heading: bool
    merge_single: bool
    page_fmt: str
    units_fmt: str
    hdr_h: float
    margin_x: float = 44.0

    @property
    def lead(self):
        return self.size * 1.3


STYLES = {
    "classic_serif": Style("classic_serif", "Times-Roman", "Times-Bold", "Times-Italic", 8.6, LETTER, False,
                           "center", True, False, False, False, ("cost", "fv", "pct"), True, False,
                           "- {n} -", "(in {u})", 92),
    "modern_sans": Style("modern_sans", "Helvetica", "Helvetica-Bold", "Helvetica-Oblique", 8.0, A4, False,
                         "left", False, True, False, False, ("fv", "cost", "pct"), False, True,
                         "Page {n} of {N}", "(Dollars in {u})", 96),
    "wide_typewriter": Style("wide_typewriter", "Courier", "Courier-Bold", "Courier-Oblique", 7.6, LETTER, True,
                             "split", False, False, False, True, ("shares", "cost", "fv", "pct"), True, False,
                             "[{n}]", "(U.S. dollars in {u})", 78, 36.0),
    "boxed_grid": Style("boxed_grid", "Helvetica", "Helvetica-Bold", "Helvetica-Oblique", 7.8, LETTER, True,
                        "band", True, False, True, False, ("shares", "fv", "cost", "pct"), False, True,
                        "{n}", "(USD, in {u})", 84, 36.0),
}


# ----------------------------------------------------------------------------
# Word lists
# ----------------------------------------------------------------------------
PREFIX = ["Alder", "Brindle", "Corvane", "Dunmore", "Everly", "Fenwick", "Garrow", "Halvard", "Ironvale",
          "Kestrel", "Lindqvist", "Marlowe", "Norcastle", "Oakhaven", "Pellam", "Quillon", "Rosewick", "Sedley",
          "Tamsin", "Ulverton", "Vantry", "Wexford", "Yarrow", "Zephra", "Ashgrove", "Bexley", "Carrow",
          "Dellwood", "Embry", "Fallowfield", "Greywell", "Hartsmoor", "Ivelow", "Jessop", "Kingsmarsh",
          "Lorrimer", "Mereton", "Northfold", "Orrin", "Penhallow", "Radnor", "Stanmoor", "Thornby",
          "Underhill", "Valdane", "Whitlock", "Yewdale", "Amberly", "Bracken", "Cullen"]
SECTORS = {
    "buyout": ["Business services", "Consumer products", "Healthcare services", "Industrial manufacturing",
               "Software and technology", "Transportation and logistics", "Energy services", "Financial services"],
    "venture": ["Enterprise software", "Biotechnology", "Fintech", "Consumer internet", "Climate technology",
                "Digital health", "Semiconductors", "Cybersecurity"],
    "credit": ["Business services", "Healthcare", "Software", "Consumer", "Industrials", "Insurance services",
               "Real estate services", "Specialty finance"],
    "fof": ["Buyout", "Growth equity", "Venture capital", "Secondary", "Real assets", "Private credit"],
}
NOUNS = {
    "Business services": ["Staffing", "Facilities", "Advisory", "Outsourcing"],
    "Consumer products": ["Brands", "Foods", "Outdoor", "Home Goods"],
    "Healthcare services": ["Care", "Diagnostics", "Therapy", "Clinics"],
    "Industrial manufacturing": ["Fabrication", "Components", "Precision", "Tooling"],
    "Software and technology": ["Systems", "Analytics", "Cloud", "Data"],
    "Transportation and logistics": ["Freight", "Logistics", "Fleet", "Cold Chain"],
    "Energy services": ["Energy", "Pipeline", "Drilling Services", "Grid"],
    "Financial services": ["Capital", "Payments", "Lending", "Underwriters"],
    "Enterprise software": ["Software", "Workflow", "Platform", "Labs"],
    "Biotechnology": ["Biosciences", "Therapeutics", "Genomics", "Pharma"],
    "Fintech": ["Pay", "Ledger", "Credit", "Wallet"],
    "Consumer internet": ["Social", "Market", "Media", "Play"],
    "Climate technology": ["Carbon", "Solar", "Battery", "Hydrogen"],
    "Digital health": ["Health", "Telecare", "Wellness", "Vitals"],
    "Semiconductors": ["Silicon", "Photonics", "Devices", "Micro"],
    "Cybersecurity": ["Security", "Shield", "Identity", "Sentinel"],
    "Healthcare": ["Health", "Medical", "Pharmacy", "Dental"],
    "Software": ["Software", "Digital", "Applications", "Technologies"],
    "Consumer": ["Retail", "Restaurants", "Apparel", "Leisure"],
    "Industrials": ["Industries", "Materials", "Equipment", "Aerospace"],
    "Insurance services": ["Insurance Services", "Risk", "Claims", "Brokerage"],
    "Real estate services": ["Property", "Realty Services", "Title", "Facilities Mgmt"],
    "Specialty finance": ["Finance", "Leasing", "Receivables", "Funding"],
    "Buyout": ["Buyout Partners"], "Growth equity": ["Growth Partners"], "Venture capital": ["Venture Partners"],
    "Secondary": ["Secondary Partners"], "Real assets": ["Real Assets"], "Private credit": ["Credit Opportunities"],
}
GEOS = ["United States", "United Kingdom", "Germany", "France", "Canada", "Singapore", "India", "Brazil"]
GEO_W = [60, 9, 8, 5, 8, 4, 3, 3]
GEO_CCY = {"United Kingdom": "GBP", "Germany": "EUR", "France": "EUR", "Canada": "CAD"}
FX = {"EUR": 1.0850, "GBP": 1.2650, "CAD": 0.7410}
GEO_SUFFIX = {"Germany": " GmbH", "United Kingdom": " Ltd.", "France": " S.A.S.", "Canada": " ULC", "Singapore": " Pte. Ltd.",
              "India": " Pvt. Ltd.", "Brazil": " Ltda."}
US_SUFFIX = [", Inc.", " Holdings, LLC", " Group, Inc.", " Corp.", " Technologies, Inc.", " Holdings, Inc."]
INSTR = {
    "buyout": [("Common stock", "Equity", 4), ("Preferred stock", "Equity", 4), ("Membership units", "Equity", 1),
               ("Senior secured term loan", "Debt", 2), ("Subordinated notes", "Debt", 2), ("Warrants", "Warrants", 1)],
    "venture": [("Series A preferred stock", "Equity", 3), ("Series B preferred stock", "Equity", 3),
                ("Series C preferred stock", "Equity", 2), ("Common stock", "Equity", 1),
                ("Convertible notes", "Debt", 2), ("Warrants", "Warrants", 1.5)],
    "credit": [("First lien term loan", "Debt", 5), ("Second lien term loan", "Debt", 3), ("Unitranche loan", "Debt", 3),
               ("Revolving credit facility", "Debt", 1.5), ("Subordinated notes", "Debt", 1.5),
               ("Preferred equity", "Equity", 1), ("Warrants", "Warrants", 1)],
    "fof": [("Limited partnership interest", "Fund interests", 8), ("Co-investment interest", "Fund interests", 1)],
}
CLASS_ORDER = ["Equity", "Debt", "Warrants", "Fund interests", "Derivatives"]
CLASS_HEAD = {"Equity": "Equity securities", "Debt": "Debt securities", "Warrants": "Warrants",
              "Fund interests": "Investments in investee funds", "Derivatives": "Derivative instruments"}
FUND_WORD = ["Ardent", "Bellwether", "Calder", "Dovetail", "Eastmere", "Fairhaven", "Glenrock", "Highmoor",
             "Ingleby", "Larkspur", "Mossgate", "Nethercott", "Oldacre", "Pinecroft", "Redfern", "Saltmarsh"]
FUND_TITLE = {"buyout": "Capital Partners", "venture": "Ventures", "credit": "Direct Lending Fund",
              "fof": "Private Markets Fund of Funds"}
FUND_SECTOR = {"buyout": "Private Equity", "venture": "Venture Capital", "credit": "Private Credit",
               "fof": "Fund of Funds"}
AUDITORS = [("Harrow & Lyle LLP", "Chicago, Illinois"), ("Pemberton Quill LLP", "Boston, Massachusetts"),
            ("Askew, Rane & Co. LLP", "New York, New York"), ("Doverell & Marsh LLP", "San Francisco, California"),
            ("Tallis Greer LLP", "Dallas, Texas"), ("Wexcombe Hale LLP", "Atlanta, Georgia")]
ROMAN = ["I", "II", "III", "IV", "V", "VI", "VII"]
FOOTNOTES = {"1": "Non-income producing security.", "2": "Restricted security; not registered for public sale.",
             "3": "Investment in an affiliated company as defined by the Investment Company Act of 1940.",
             "4": "Pledged as collateral under the Fund's credit facility."}
PERIOD_ENDS = [dt.date(2024, 12, 31), dt.date(2025, 12, 31), dt.date(2025, 6, 30), dt.date(2025, 9, 30)]


# ----------------------------------------------------------------------------
# Data model
# ----------------------------------------------------------------------------
@dataclass
class Holding:
    company: str
    instrument: str
    asset_class: str
    sector: str
    geography: str
    cost: int
    fv: int
    shares: str = ""
    currency: str = "USD"
    level: str = "3"
    marks: list = field(default_factory=list)       # company-name footnote markers
    inst_marks: list = field(default_factory=list)  # instrument-row footnote markers
    page: int = 0
    cell_cost: str = ""
    cell_fv: str = ""


@dataclass
class Spec:
    doc_id: str
    dims: dict
    flags: set
    seed: int
    edge: str = ""
    status: str = "active"


def rg(x, g):
    return int(round(x / g)) * g


GRAN = {"dollars_plain": 1, "dollars_first": 1, "thousands": 1000, "millions": 100_000}
UNIT_NAME = {"dollars_plain": None, "dollars_first": None, "thousands": "thousands", "millions": "millions"}
UNIT_MULT = {"dollars_plain": 1, "dollars_first": 1, "thousands": 1000, "millions": 1_000_000}


class Fmt:
    def __init__(self, numfmt):
        self.numfmt = numfmt
        self.div = UNIT_MULT[numfmt]
        self.dec = 1 if numfmt == "millions" else 0
        self.zero_dash = numfmt != "dollars_plain"
        self.dollar_all = numfmt == "dollars_plain"

    def txt(self, v: int) -> str:
        if v == 0:
            return "—" if self.zero_dash else ("0.0" if self.dec else "0")
        s = f"{abs(v) / self.div:,.{self.dec}f}"
        return f"({s})" if v < 0 else s

    def plain(self, v: int) -> str:  # for prose, always whole dollars
        return f"${v:,}" if v >= 0 else f"$({-v:,})"


def pct_txt(p: float) -> str:
    s = f"{abs(p) * 100:.1f}"
    return f"({s})%" if p < 0 else f"{s}%"


# ----------------------------------------------------------------------------
# Fund builder
# ----------------------------------------------------------------------------
def wchoice(rng, items, weights):
    return rng.choices(items, weights=weights, k=1)[0]


def roman_name(n):
    return ROMAN[n % len(ROMAN)]


def build_holdings(rng, spec, n, g, T, ft, multi, foot):
    sectors = SECTORS[ft]
    insts = INSTR[ft]
    hs: list[Holding] = []
    names = set()
    base = T / n
    wrap = "wrap_names" in spec.flags
    while len(hs) < n:
        sector = rng.choice(sectors)
        geo = wchoice(rng, GEOS, GEO_W)
        if ft == "fof":
            geo = rng.choice(["United States", "United States", "United Kingdom", "Cayman Islands", "Luxembourg"])
            while True:
                nm = f"{rng.choice(PREFIX)} {NOUNS[sector][0]} {roman_name(rng.randrange(7))}, L.P."
                if nm not in names:
                    break
        else:
            while True:
                pre = rng.choice(PREFIX)
                if wrap:
                    pre = f"{pre} {rng.choice(PREFIX)} {rng.choice(['International', 'Diversified', 'Integrated'])}"
                suffix = GEO_SUFFIX[geo] if geo in GEO_SUFFIX else rng.choice(US_SUFFIX)
                if wrap:
                    suffix = " Specialty " + rng.choice(["Services", "Solutions"]) + " Holdings" + suffix
                nm = f"{pre} {rng.choice(NOUNS[sector])}{suffix}"
                if nm not in names:
                    break
        names.add(nm)
        ccy = GEO_CCY.get(geo, "USD") if multi else "USD"
        k = wchoice(rng, [1, 2, 3], [0.5, 0.35, 0.15] if ft not in ("fof", "credit") else [0.75, 0.25, 0.0])
        if ft == "fof":
            k = min(k, 2)
        pool = list(insts)
        chosen = []
        for _ in range(min(k, len(pool))):
            it = wchoice(rng, pool, [p[2] for p in pool])
            pool.remove(it)
            chosen.append(it)
        chosen.sort(key=lambda it: insts.index(it))
        w = rng.lognormvariate(0, 0.8)
        marks = []
        if foot and rng.random() < 0.4:
            marks = sorted(rng.sample(["1", "2", "3", "4"], rng.choice([1, 1, 2])))
        public = ft == "buyout" and rng.random() < 0.15
        for (it, ac, _w) in chosen:
            share = 1.0 if ac != "Warrants" else 0.08
            if ac == "Debt":
                share = 1.6
            raw = base * w * share * rng.lognormvariate(0, 0.35)
            cost = max(g, rg(raw, g))
            if ac == "Debt":
                m = min(1.06, max(0.4, rng.gauss(0.99, 0.03 if ft == "credit" else 0.06)))
            elif ac == "Equity":
                m = {"venture": rng.lognormvariate(0.15, 0.7), "buyout": max(0.15, rng.gauss(1.2, 0.5)),
                     "credit": max(0.3, rng.gauss(1.0, 0.2))}[ft]
            elif ac == "Warrants":
                m = rng.uniform(0.2, 3.0)
            else:
                m = max(0.5, rng.gauss(1.15, 0.3))
            if ac == "Warrants" and rng.random() < 0.4:
                cost = 0
                fv = max(g, rg(raw * 1.5, g))
            else:
                fv = max(g, rg(cost * m, g))
            if ac != "Fund interests" and rng.random() < 0.03:
                fv = 0
            if ac == "Debt":
                shares = str(rg(cost / rng.uniform(0.97, 1.0), g) if cost else 0)
            elif ac == "Fund interests":
                shares = ""
            else:
                shares = str(max(1, int((cost or fv) / rng.uniform(1.0, 40.0))))
            if ft == "fof":
                level = "NAV"
            elif ac == "Equity" and public:
                level = "1"
            elif ac == "Debt" and rng.random() < (0.25 if ft == "credit" else 0.2):
                level = "2"
            else:
                level = "3"
            im = [rng.choice(["1", "2"])] if foot and rng.random() < 0.2 else []
            hs.append(Holding(nm, it, ac, sector, geo, cost, fv, shares, ccy, level, list(marks), im))
            if len(hs) >= n:
                break
    return hs


def add_special(rng, spec, hs, g, T, ft):
    if "derivatives" in spec.flags:
        for nm, it, sign in [("Cardell Bank N.A.", "Interest rate swap", -1), ("Merrow Capital Markets Ltd.", "Foreign currency forward", -1),
                             ("Tessel Securities LLC", "Interest rate cap", 1)]:
            fv = sign * max(g, rg(T * rng.uniform(0.0006, 0.003), g))
            hs.append(Holding(nm, it, "Derivatives", "Hedging instruments", "United States", 0, fv, "", "USD", "2"))
    if "dup_names" in spec.flags:
        cands = [h for h in hs if h.geography == "United States" and h.asset_class in ("Equity", "Debt")]
        for h in rng.sample(cands, min(3, len(cands))):
            geo = rng.choice([x for x in ("Germany", "Canada", "United Kingdom") if x != h.geography])
            c2 = max(g, rg(h.cost * rng.uniform(0.2, 0.6), g))
            f2 = max(g, rg(h.fv * rng.uniform(0.2, 0.6), g))
            hs.append(Holding(h.company, h.instrument, h.asset_class, h.sector, geo, c2, f2, h.shares, "USD",
                              h.level, list(h.marks), list(h.inst_marks)))


def sort_key(hier, ft):
    insts = [i[0] for i in INSTR[ft]] + ["Interest rate swap", "Foreign currency forward", "Interest rate cap"]

    def ik(h):
        return insts.index(h.instrument) if h.instrument in insts else 99

    geo_rank = lambda h: (0 if h.geography == "United States" else 1, h.geography)
    if hier == "geo_sector":
        return lambda h: (geo_rank(h), h.sector, h.company, ik(h))
    if hier == "sector":
        return lambda h: (h.sector, h.company, h.geography, ik(h))
    if hier == "flat":
        return lambda h: (h.company, h.geography, ik(h))
    return lambda h: (CLASS_ORDER.index(h.asset_class), h.company, h.geography, ik(h))


@dataclass
class Fund:
    spec: Spec
    name: str
    gp: str
    auditor: str
    auditor_city: str
    period_end: dt.date
    report_date: dt.date
    holdings: list
    S: dict
    fx: dict


def build_statements(rng, spec, hs, g, ft):
    T = sum(h.fv for h in hs)
    cost = sum(h.cost for h in hs)
    S = {"total_cost": cost, "total_fv": T}
    cash = max(g, rg(T * rng.uniform(0.03, 0.12), g))
    recv = max(g, rg(T * rng.uniform(0.004, 0.02), g))
    precv = rg(T * rng.uniform(0.0, 0.01), g) if rng.random() < 0.6 else 0
    prepaid = max(g, rg(T * rng.uniform(0.0005, 0.002), g))
    assets = T + cash + recv + precv + prepaid
    mfp = max(g, rg(T * rng.uniform(0.004, 0.01), g))
    accr = max(g, rg(T * rng.uniform(0.001, 0.004), g))
    due = rg(T * rng.uniform(0.0, 0.003), g) if rng.random() < 0.6 else 0
    debt = rg(T * rng.uniform(0.15, 0.35), g) if ft == "credit" else 0
    liab = mfp + accr + due + debt
    PC = assets - liab
    S.update(cash=cash, recv=recv, precv=precv, prepaid=prepaid, assets=assets, mfp=mfp, accr=accr, due=due,
             debt=debt, liab=liab, pc=PC)
    # operations
    if ft == "credit":
        interest = rg(T * rng.uniform(0.08, 0.11), g)
    elif ft == "fof":
        interest = rg(T * rng.uniform(0.0005, 0.004), g)
    else:
        interest = rg(T * rng.uniform(0.005, 0.04), g)
    divs = rg(T * rng.uniform(0.0, 0.01), g) if ft in ("buyout", "venture") and rng.random() < 0.6 else 0
    oth_inc = rg(T * rng.uniform(0.0, 0.004), g) if rng.random() < 0.5 else 0
    mgmt = max(g, rg(T * rng.uniform(0.012, 0.02), g))
    prof = max(g, rg(T * rng.uniform(0.002, 0.004), g))
    admin = max(g, rg(T * rng.uniform(0.001, 0.003), g))
    org = rg(T * rng.uniform(0.0005, 0.002), g) if rng.random() < 0.4 else 0
    intexp = rg(debt * 0.07, g) if debt else 0
    oth_exp = rg(T * rng.uniform(0.0005, 0.002), g) if rng.random() < 0.7 else 0
    income = interest + divs + oth_inc
    exp = mgmt + prof + admin + org + intexp + oth_exp
    nii = income - exp
    R = rg(T * rng.uniform(-0.02, 0.06), g)
    U = rg(T * rng.uniform(-0.06, 0.14), g)
    ops = nii + R + U
    S.update(interest=interest, divs=divs, oth_inc=oth_inc, income=income, mgmt=mgmt, prof=prof, admin=admin,
             org=org, intexp=intexp, oth_exp=oth_exp, exp=exp, nii=nii, R=R, U=U, ops=ops)
    C = rg(T * rng.uniform(0.05, 0.25), g)
    D = rg(T * rng.uniform(0.0, 0.1), g) if rng.random() < 0.8 else 0
    B = PC - (C - D + ops)
    assert B > 0.2 * PC, "beginning capital implausible"
    gp_pct = rng.uniform(0.01, 0.02)
    split = lambda x: (rg(x * gp_pct, g), x - rg(x * gp_pct, g))
    items = {"begin": B, "contrib": C, "distr": -D, "nii": nii, "R": R, "U": U}
    cols = {k: split(v) for k, v in items.items()}
    end_gp = sum(v[0] for v in cols.values())
    end_lp = sum(v[1] for v in cols.values())
    assert end_gp + end_lp == PC
    S.update(cap=cols, end_gp=end_gp, end_lp=end_lp, B=B, C=C, D=D)
    # cash flows
    Sproc = rg(T * rng.uniform(0.05, 0.2), g)
    d_recv = rg(recv * rng.uniform(-0.3, 0.3), g)
    d_pay = rg((mfp + accr) * rng.uniform(-0.2, 0.2), g)
    borrow = rg(debt * rng.uniform(0.1, 0.5), g) if debt else 0
    d_cash = rg(cash * rng.uniform(-0.4, 0.4), g)
    P = nii + Sproc - d_recv + d_pay + C - D + borrow - d_cash
    assert P > 0
    op_cf = nii - P + Sproc - d_recv + d_pay
    fin_cf = C - D + borrow
    assert op_cf + fin_cf == d_cash
    S.update(Sproc=Sproc, d_recv=d_recv, d_pay=d_pay, borrow=borrow, d_cash=d_cash, P=P, op_cf=op_cf,
             fin_cf=fin_cf, cash_begin=cash - d_cash)
    # hierarchy table
    tbl = {}
    for h in hs:
        row = tbl.setdefault(h.asset_class, {"1": 0, "2": 0, "3": 0, "NAV": 0})
        row[h.level] += h.fv
    S["levels"] = tbl
    S["unfunded"] = rg(PC * rng.uniform(0.15, 0.4), g)
    S["commitments"] = rg(PC * rng.uniform(1.2, 2.0), g)
    avg = (B + PC) / 2
    S["exp_ratio"] = exp / avg
    S["nii_ratio"] = nii / avg
    S["total_return"] = ops / B
    return S


def build_fund(spec: Spec, n: int) -> Fund:
    rng = random.Random(spec.seed)
    d = spec.dims
    ft = d["fund_type"]
    numfmt = d["numfmt"]
    g = GRAN[numfmt]
    lo, hi = {"dollars_plain": (30e6, 250e6), "dollars_first": (30e6, 250e6),
              "thousands": (120e6, 900e6), "millions": (1e9, 6e9)}[numfmt]
    T = math.exp(rng.uniform(math.log(lo), math.log(hi)))
    multi = "multicurrency" in spec.flags
    foot = "footnotes" in spec.flags
    hs = build_holdings(rng, spec, n, g, T, ft, multi, foot)
    add_special(rng, spec, hs, g, T, ft)
    hs.sort(key=sort_key(d["hierarchy"], ft))
    S = build_statements(rng, spec, hs, g, ft)
    word = rng.choice(FUND_WORD)
    rn = roman_name(rng.randrange(7))
    aud, city = rng.choice(AUDITORS)
    pe = rng.choice(PERIOD_ENDS)
    fx = {}
    if multi:
        for ccy, rate in FX.items():
            usd = sum(h.fv for h in hs if h.currency == ccy)
            if usd:
                fx[ccy] = {"rate": rate, "usd": usd, "local": int(round(usd / rate))}
    return Fund(spec, f"{word} {FUND_TITLE[ft]} {rn}, L.P.", f"{word} Capital GP {rn}, LLC", aud, city, pe,
                pe + dt.timedelta(days=rng.randint(60, 100)), hs, S, fx)


# ----------------------------------------------------------------------------
# SOI lines + layout
# ----------------------------------------------------------------------------
HEADS = {"head", "chead"}


@dataclass
class Line:
    kind: str            # head chead inst sub total note
    depth: int
    label: str
    vals: dict = field(default_factory=dict)
    hold: Holding | None = None
    anc: tuple = ()
    cont: bool = False
    base: str = ""
    wrapped: list = field(default_factory=list)


def marks_txt(h: Holding, with_ccy=True):
    s = "".join(f" ({m})" for m in h.marks)
    if with_ccy and h.currency != "USD":
        s += f" [{h.currency}]"
    return s


def build_soi_lines(fund: Fund, st: Style) -> list[Line]:
    hier = fund.spec.dims["hierarchy"]
    hs = fund.holdings
    PC = fund.S["pc"]
    L: list[Line] = []

    def vals(rows):
        c = sum(h.cost for h in rows)
        f = sum(h.fv for h in rows)
        return {"cost": c, "fv": f, "pct": f / PC}

    def company_groups(rows):
        out = []
        for h in rows:
            if out and out[-1][0].company == h.company and out[-1][0].geography == h.geography:
                out[-1].append(h)
            else:
                out.append([h])
        return out

    def inst_label(h):
        return h.instrument + "".join(f" ({m})" for m in h.inst_marks)

    def emit_company(rows, depth, anc):
        for grp in company_groups(rows):
            h0 = grp[0]
            if hier == "flat":
                for h in grp:
                    L.append(Line("inst", depth, f"{h.company}{marks_txt(h)}, {inst_label(h)}", hold=h, anc=anc))
            elif len(grp) == 1 and st.merge_single:
                h = grp[0]
                L.append(Line("inst", depth, f"{h.company}{marks_txt(h)}, {inst_label(h)}", hold=h, anc=anc))
            else:
                ch = Line("chead", depth, f"{h0.company}{marks_txt(h0)}", anc=anc)
                L.append(ch)
                for h in grp:
                    L.append(Line("inst", depth + 1, inst_label(h), hold=h, anc=anc + (ch,)))

    def by(rows, key):
        out = {}
        for h in rows:
            out.setdefault(key(h), []).append(h)
        return out

    def sector_head_label(name, rows):
        return f"{name} ({pct_txt(sum(h.fv for h in rows) / PC)})" if st.pct_in_heading else name

    if hier == "geo_sector":
        for geo, grows in by(hs, lambda h: h.geography).items():
            gh = Line("head", 0, geo)
            L.append(gh)
            for sec, srows in by(grows, lambda h: h.sector).items():
                sh = Line("head", 1, sector_head_label(sec, srows), anc=(gh,), base=sec)
                L.append(sh)
                emit_company(srows, 2, (gh, sh))
                v = vals(srows)
                if st.pct_in_heading:
                    v.pop("pct")
                L.append(Line("sub", 1, f"Total {sec}", v, anc=(gh, sh)))
            L.append(Line("sub", 0, f"Total {geo}", vals(grows), anc=(gh,)))
    elif hier == "sector":
        for sec, srows in by(hs, lambda h: h.sector).items():
            sh = Line("head", 0, sector_head_label(sec, srows), base=sec)
            L.append(sh)
            emit_company(srows, 1, (sh,))
            v = vals(srows)
            if st.pct_in_heading:
                v.pop("pct")
            L.append(Line("sub", 0, f"Total {sec}", v, anc=(sh,)))
    elif hier == "flat":
        emit_company(hs, 0, ())
    else:
        for ac, rows in by(hs, lambda h: h.asset_class).items():
            ah = Line("head", 0, CLASS_HEAD[ac])
            L.append(ah)
            emit_company(rows, 1, (ah,))
            L.append(Line("sub", 0, f"Total {CLASS_HEAD[ac].lower()}", vals(hs and rows), anc=(ah,)))
    L.append(Line("total", 0, "Total investments", vals(hs)))
    used = sorted({m for h in hs for m in h.marks + h.inst_marks})
    for m in used:
        L.append(Line("note", 0, f"({m}) {FOOTNOTES[m]}"))
    if any(h.currency != "USD" for h in hs):
        L.append(Line("note", 0, "[EUR], [GBP], [CAD] denote the local currency of the investment; amounts are in U.S. dollars."))
    L.append(Line("note", 0, "Percentages are of total partners' capital."))
    return L


@dataclass
class Geom:
    W: float
    H: float
    mx: float
    desc_x: float
    desc_w: float
    colw: dict
    right: dict
    avail: float
    top: float
    indent: float = 9.0


def soi_geom(st: Style) -> Geom:
    W, H = st.pagesize
    if st.soi_landscape:
        W, H = max(W, H), min(W, H)
    land = st.soi_landscape
    colw = {"cost": 96 if land else 80, "fv": 96 if land else 80, "pct": 84 if land else 56,
            "shares": 100 if land else 84}
    x = W - st.margin_x
    right = {}
    for tok in reversed(st.cols):
        right[tok] = x
        x -= colw[tok]
    top = H - st.hdr_h - 30
    return Geom(W, H, st.margin_x, st.margin_x, x - st.margin_x - 8, colw, right, top - 72, top)


def line_h(L: Line, st: Style, geo: Geom) -> float:
    pad = {"sub": 2, "total": 4, "head": 2 if L.depth == 0 else 0}.get(L.kind, 0)
    return max(1, len(L.wrapped)) * st.lead + pad


def prep(L: Line, st: Style, geo: Geom):
    font = st.bold if L.kind in ("head", "sub", "total") else st.font
    if L.kind == "note":
        L.wrapped = simpleSplit(L.label, st.ital, st.size - 1, geo.W - 2 * geo.mx)
        return
    w = geo.desc_w - L.depth * geo.indent - (6 if L.kind == "inst" else 0)
    L.wrapped = simpleSplit(L.label, font, st.size, w) or [""]


def layout_soi(lines: list[Line], st: Style, geo: Geom) -> list[list[Line]]:
    for L in lines:
        prep(L, st, geo)
    pages, cur, used = [], [], 0.0
    i = 0
    while i < len(lines):
        L = lines[i]
        if L.kind in HEADS:
            j, need = i, 0.0
            while j < len(lines) and lines[j].kind in HEADS:
                need += line_h(lines[j], st, geo)
                j += 1
            if j < len(lines):
                need += line_h(lines[j], st, geo)
        else:
            need = line_h(L, st, geo)
        if used + need > geo.avail and cur:
            pages.append(cur)
            cur, used = [], 0.0
            for a in L.anc:
                c = Line(a.kind, a.depth, (a.base or a.label) + " (continued)", cont=True)
                prep(c, st, geo)
                cur.append(c)
                used += line_h(c, st, geo)
        cur.append(L)
        used += line_h(L, st, geo)
        i += 1
    if cur:
        pages.append(cur)
    return pages


# ----------------------------------------------------------------------------
# Rendering
# ----------------------------------------------------------------------------
GREY = (0.45, 0.45, 0.45)


class Renderer:
    def __init__(self, fund: Fund, st: Style, target, total_pages=None):
        self.f, self.st = fund, st
        self.fmt = Fmt(fund.spec.dims["numfmt"])
        self.buf = target
        self.c = canvas.Canvas(target, pagesize=st.pagesize, invariant=1)
        self.c.setTitle(fund.name + " - synthetic financial statements")
        self.c.setAuthor("autodoc_etl synthetic corpus")
        self.n = 0
        self.N = total_pages or 0
        self.W, self.H = st.pagesize
        self.dens = 0.8 if "dense" in fund.spec.flags else 1.0

    # --- page chrome ---
    def units_line(self):
        u = UNIT_NAME[self.fmt.numfmt]
        return self.st.units_fmt.format(u=u) if u else "(Expressed in U.S. dollars)"

    def begin(self, title, sub=None, landscape=False, units=False, plain_chrome=False):
        c, st = self.c, self.st
        if self.n:
            c.showPage()
        self.n += 1
        self.W, self.H = (max(st.pagesize), min(st.pagesize)) if landscape else st.pagesize
        c.setPageSize((self.W, self.H))
        mx = st.margin_x
        f = self.f
        date_s = f"As of {f.period_end:%B} {f.period_end.day}, {f.period_end.year}" if sub is None else sub
        y = self.H - 40
        if st.header_kind == "center":
            c.setFont(st.bold, 11); c.drawCentredString(self.W / 2, y, f.name)
            c.setFont(st.bold, 10); c.drawCentredString(self.W / 2, y - 15, title)
            c.setFont(st.ital, 9); c.drawCentredString(self.W / 2, y - 28, date_s)
            yy = y - 40
            if units:
                c.setFont(st.ital, 8.5); c.drawCentredString(self.W / 2, yy, self.units_line()); yy -= 11
            c.setLineWidth(0.6); c.line(mx, yy - 2, self.W - mx, yy - 2)
        elif st.header_kind == "left":
            c.setFont(st.font, 7.5); c.setFillGray(0.4); c.drawString(mx, y + 8, f.name.upper()); c.setFillGray(0)
            c.setFont(st.bold, 15); c.drawString(mx, y - 12, title)
            c.setFont(st.font, 9); c.drawString(mx, y - 26, date_s)
            if units:
                c.setFont(st.ital, 8.5); c.drawString(mx, y - 38, self.units_line())
        elif st.header_kind == "split":
            c.setFont(st.font, 8); c.drawString(mx, y + 6, f.name.upper())
            c.drawRightString(self.W - mx, y + 6, f"{f.period_end:%d-%b-%Y}".upper())
            c.setFont(st.bold, 9.5); c.drawCentredString(self.W / 2, y - 10, title.upper())
            c.setFont(st.font, 8); c.drawCentredString(self.W / 2, y - 22, date_s)
            if units:
                c.drawCentredString(self.W / 2, y - 32, self.units_line())
            c.setDash(1, 2); c.line(mx, y - 38 if units else y - 28, self.W - mx, y - 38 if units else y - 28); c.setDash()
        else:
            c.setFillColorRGB(0.13, 0.22, 0.34); c.rect(0, self.H - 56, self.W, 56, stroke=0, fill=1)
            c.setFillGray(1); c.setFont(st.bold, 12); c.drawString(mx, self.H - 28, title)
            c.setFont(st.font, 8); c.drawString(mx, self.H - 42, date_s + ("   " + self.units_line() if units else ""))
            c.drawRightString(self.W - mx, self.H - 28, f.name); c.setFillGray(0)
        # footer
        c.setFont(st.font, 6.5); c.setFillGray(0.5); c.drawString(mx, 22, FOOTER)
        pn = st.page_fmt.format(n=self.n, N=self.N or "?")
        c.setFont(st.font, 8); c.setFillGray(0.25)
        if st.key == "modern_sans":
            c.drawRightString(self.W - mx, 22, pn)
        elif st.key == "boxed_grid":
            c.drawRightString(self.W - mx, 22, pn)
        else:
            c.drawCentredString(self.W / 2, 22, pn)
        c.setFillGray(0)

    def top_y(self):
        return self.H - self.st.hdr_h - 10

    # --- numbers ---
    def put_num(self, xr, xl, y, text, dollar, size=None, font=None, bold=False):
        c, st = self.c, self.st
        font = font or (st.bold if bold else st.font)
        size = size or st.size
        c.setFont(font, size)
        pw = stringWidth(")", font, size)
        x = xr if text.endswith(")") else xr - pw
        c.drawRightString(x, y, text)
        if dollar:
            c.drawString(xl, y, "$")

    # --- statements ---
    def table(self, y, colhdrs, lines, colw=92, label_w=None, size=None):
        """lines: (kind, label, [vals], depth). kinds: head item sub total gap. Returns new y."""
        c, st, fmt = self.c, self.st, self.fmt
        size = size or st.size + 0.6
        lead = size * 1.4
        mx = st.margin_x
        n = len(colhdrs)
        x = self.W - mx
        rights = []
        for _ in range(n):
            rights.append(x)
            x -= colw
        rights.reverse()
        left = x
        if colhdrs and any(colhdrs):
            c.setFont(st.bold, size - 0.4)
            for r, hd in zip(rights, colhdrs):
                for k, part in enumerate(reversed(hd.split("|"))):
                    c.drawRightString(r, y - 4 + k * (size + 1) - (size + 1) * (hd.count("|")), part)
            y -= lead + (size + 1) * (max(h.count("|") for h in colhdrs))
            if st.rules:
                c.setLineWidth(0.5); c.line(left, y + 3, self.W - mx, y + 3)
        first_done = [False] * n
        zebra = 0
        for kind, label, vals, depth in lines:
            if kind == "gap":
                y -= lead * 0.5
                continue
            base = y - lead * 0.78
            if st.zebra and kind == "item":
                zebra ^= 1
                if zebra:
                    c.setFillGray(0.94); c.rect(mx - 2, y - lead + 2, self.W - 2 * mx + 4, lead, stroke=0, fill=1); c.setFillGray(0)
            font = st.bold if kind in ("head", "total") else st.font
            c.setFont(font, size)
            lw = (rights[0] - colw) - (mx + depth * 10) - 4 if rights else self.W - 2 * mx
            txt = label
            for k, part in enumerate(simpleSplit(txt, font, size, max(80, lw))):
                c.drawString(mx + depth * 10, base - k * lead, part)
                if k:
                    y -= lead
            if kind in ("sub", "total") and st.rules or (kind == "total" and st.grid):
                for r in rights:
                    c.setLineWidth(0.5); c.line(r - colw + 14, y + 1, r, y + 1)
            for k, (r, v) in enumerate(zip(rights, vals)):
                if v is None:
                    continue
                dollar = False
                if isinstance(v, int):
                    dollar = fmt.dollar_all or kind == "total" or (not first_done[k] and kind in ("item", "sub"))
                    first_done[k] = True
                    self.put_num(r, r - colw + 8, base, fmt.txt(v), dollar, size, bold=kind in ("head", "total", "sub"))
                else:
                    self.put_num(r, r - colw + 8, base, str(v), False, size)
            if kind == "total":
                c.setLineWidth(0.5)
                for r in rights:
                    c.line(r - colw + 14, y - lead + 1.2, r, y - lead + 1.2)
                    if st.key in ("classic_serif",):
                        c.line(r - colw + 14, y - lead - 0.8, r, y - lead - 0.8)
            if st.grid:
                c.setLineWidth(0.3); c.setStrokeGray(0.6); c.line(mx, y - lead + 1, self.W - mx, y - lead + 1); c.setStrokeGray(0)
            y -= lead
        return y - 6

    def paragraph(self, y, text, bold=False, size=None, indent=0, ital=False):
        st, c = self.st, self.c
        size = size or st.size + 1
        font = st.bold if bold else (st.ital if ital else st.font)
        c.setFont(font, size)
        for part in simpleSplit(text, font, size, self.W - 2 * st.margin_x - indent):
            c.drawString(st.margin_x + indent, y - size, part)
            y -= size * 1.3
        return y - 4

    def cover(self):
        c, st, f = self.c, self.st, self.f
        self.begin("Financial Statements", sub=f"Year ended {f.period_end:%B} {f.period_end.day}, {f.period_end.year}")
        y = self.H * 0.55
        c.setFont(st.bold, 20)
        for line in simpleSplit(f.name, st.bold, 20, self.W - 120):
            c.drawCentredString(self.W / 2, y, line); y -= 26
        c.setFont(st.font, 12)
        c.drawCentredString(self.W / 2, y - 6, "Financial Statements and Independent Auditors' Report")
        c.drawCentredString(self.W / 2, y - 24, f"Year ended {f.period_end:%B} {f.period_end.day}, {f.period_end.year}")

    def audit_report(self):
        st, f = self.st, self.f
        self.begin("Independent Auditors' Report", sub="")
        y = self.top_y() + 10
        paras = [
            (f"To the Partners of {f.name}", True),
            ("Opinion", True),
            (f"We have audited the financial statements of {f.name} (the Fund), which comprise the statement of assets and "
             f"liabilities, including the schedule of investments, as of {f.period_end:%B} {f.period_end.day}, {f.period_end.year}, "
             "and the related statements of operations, changes in partners' capital and cash flows for the year then ended, "
             "and the related notes to the financial statements.", False),
            ("In our opinion, the accompanying financial statements present fairly, in all material respects, the financial "
             "position of the Fund as of that date and the results of its operations, the changes in its partners' capital and "
             "its cash flows for the year then ended in accordance with accounting principles generally accepted in the "
             "United States of America.", False),
            ("Basis for opinion", True),
            ("We conducted our audit in accordance with auditing standards generally accepted in the United States of America. "
             "We are required to be independent of the Fund and to meet our other ethical responsibilities relevant to our audit. "
             "We believe the audit evidence we have obtained is sufficient and appropriate to provide a basis for our opinion.", False),
            ("Responsibilities of management", True),
            ("Management is responsible for the preparation and fair presentation of the financial statements, including the "
             "valuation of investments for which market quotations are not readily available, and for the design and operation "
             "of internal control relevant to that preparation.", False),
            ("Auditors' responsibilities", True),
            ("Our objectives are to obtain reasonable assurance about whether the financial statements as a whole are free from "
             "material misstatement and to issue a report that includes our opinion. Because investments valued using significant "
             "unobservable inputs involve judgment, we tested the methods, inputs and assumptions used by the general partner.", False),
        ]
        for text, b in paras:
            y = self.paragraph(y, text, bold=b, size=st.size + 1.2)
            y -= 3
        y -= 14
        self.c.setFont(st.ital, 16)
        self.c.drawString(st.margin_x, y, f.auditor)
        self.c.setFont(st.font, 9)
        self.c.drawString(st.margin_x, y - 16, f.auditor_city)
        self.c.drawString(st.margin_x, y - 28, f"{f.report_date:%B} {f.report_date.day}, {f.report_date.year}")

    # statements built from S
    def sal(self):
        f, S, fmt = self.f, self.f.S, self.fmt
        self.begin("Statement of Assets and Liabilities", units=True)
        y = self.top_y()
        lines = [("head", "Assets", [None], 0),
                 ("item", f"Investments, at fair value (cost {fmt.plain(S['total_cost'])})" if fmt.numfmt in ("dollars_plain", "dollars_first")
                  else f"Investments, at fair value (cost ${fmt.txt(S['total_cost'])})", [S["total_fv"]], 1),
                 ("item", "Cash and cash equivalents", [S["cash"]], 1),
                 ("item", "Interest and dividends receivable", [S["recv"]], 1),
                 ("item", "Receivable from portfolio companies", [S["precv"]], 1),
                 ("item", "Prepaid expenses and other assets", [S["prepaid"]], 1),
                 ("total", "Total assets", [S["assets"]], 0), ("gap", "", [], 0),
                 ("head", "Liabilities", [None], 0),
                 ("item", "Management fee payable", [S["mfp"]], 1),
                 ("item", "Accrued expenses and other liabilities", [S["accr"]], 1),
                 ("item", "Due to affiliates", [S["due"]], 1)]
        if S["debt"]:
            lines.append(("item", "Credit facility payable", [S["debt"]], 1))
        lines += [("total", "Total liabilities", [S["liab"]], 0), ("gap", "", [], 0),
                  ("head", "Partners' capital", [None], 0),
                  ("item", "General partner", [S["end_gp"]], 1),
                  ("item", "Limited partners", [S["end_lp"]], 1),
                  ("total", "Total partners' capital", [S["pc"]], 0),
                  ("gap", "", [], 0),
                  ("total", "Total liabilities and partners' capital", [S["liab"] + S["pc"]], 0)]
        self.table(y, [""], lines)
        self.paragraph(120, "The accompanying notes are an integral part of these financial statements.", ital=True, size=8)

    def soi(self, pages, geo: Geom):
        st, c, fmt, f = self.st, self.c, self.fmt, self.f
        hdrs = {"cost": "Cost", "fv": "Fair value", "pct": "% of partners'|capital", "shares": "Shares or|principal"}
        for pi, items in enumerate(pages):
            self.begin("Schedule of Investments" + (" (continued)" if pi else ""), units=True, landscape=st.soi_landscape)
            y = geo.top
            # column header
            if st.key == "boxed_grid":
                c.setFillColorRGB(0.85, 0.88, 0.92); c.rect(geo.mx, y - 26, geo.W - 2 * geo.mx, 28, stroke=0, fill=1); c.setFillGray(0)
            c.setFont(st.bold, st.size)
            for tok in st.cols:
                parts = hdrs[tok].split("|")
                for k, p in enumerate(parts):
                    c.drawRightString(geo.right[tok], y - 10 - k * (st.size + 1) + (0 if len(parts) > 1 else -(st.size + 1) / 2), p)
            c.drawString(geo.mx, y - 12, "Description")
            if st.rules or st.key == "classic_serif":
                c.setLineWidth(0.6); c.line(geo.mx, y - 28, geo.W - geo.mx, y - 28)
            y -= 30
            first_done = False
            zebra = 0
            tbl_top = y
            for L in items:
                h = line_h(L, st, geo)
                base = y - st.lead * 0.78
                if L.kind == "note":
                    c.setFont(st.ital, st.size - 1)
                    for k, part in enumerate(L.wrapped):
                        c.drawString(geo.mx, y - (st.size) - k * st.lead * 0.9, part)
                    y -= len(L.wrapped) * st.lead * 0.9 + 1
                    continue
                if st.zebra and L.kind == "inst":
                    zebra ^= 1
                    if zebra:
                        c.setFillGray(0.94); c.rect(geo.mx - 2, y - h + 1, geo.W - 2 * geo.mx + 4, h, stroke=0, fill=1); c.setFillGray(0)
                font = st.bold if L.kind in ("head", "sub", "total") else (st.ital if L.cont else st.font)
                if L.kind == "chead":
                    font = st.font
                x0 = geo.desc_x + L.depth * geo.indent + (6 if L.kind == "inst" else 0)
                if L.kind in ("sub", "total") and (st.rules or st.key == "classic_serif"):
                    c.setLineWidth(0.5)
                    for tok in st.cols:
                        if tok in L.vals:
                            c.line(geo.right[tok] - geo.colw[tok] + 18, y + 0.5, geo.right[tok], y + 0.5)
                c.setFont(font, st.size)
                for k, part in enumerate(L.wrapped):
                    c.drawString(x0, base - k * st.lead, part)
                if st.leaders and L.vals and L.kind != "total":
                    first = min(st.cols, key=lambda t: geo.right[t] - geo.colw[t])
                    ex = x0 + stringWidth(L.wrapped[0], font, st.size) + 4
                    sx = geo.right[first] - geo.colw[first] - 2
                    if sx > ex + 6:
                        c.setDash(0.4, 2.2); c.setLineWidth(0.6); c.line(ex, base + 0.5, sx, base + 0.5); c.setDash()
                if L.hold is not None and not L.cont:
                    hh = L.hold
                    vals = {"cost": hh.cost, "fv": hh.fv, "shares": hh.shares}
                else:
                    vals = L.vals
                for tok in st.cols:
                    if tok not in vals or vals[tok] is None or vals[tok] == "":
                        continue
                    v = vals[tok]
                    xr = geo.right[tok]
                    if tok == "pct":
                        self.put_num(xr, xr, base, pct_txt(v), False, bold=L.kind in ("sub", "total"))
                    elif tok == "shares":
                        s = f"{int(v):,}" if L.hold and L.hold.asset_class != "Debt" else fmt.txt(int(v))
                        if L.hold and L.hold.asset_class != "Debt":
                            c.setFont(st.font, st.size); c.drawRightString(xr, base, s)
                        else:
                            self.put_num(xr, xr - geo.colw[tok] + 6, base, s, False)
                    else:
                        txt = fmt.txt(v)
                        dollar = fmt.dollar_all or L.kind == "total" or (not first_done)
                        self.put_num(xr, xr - geo.colw[tok] + 12, base, txt, dollar, bold=L.kind in ("sub", "total"))
                        if L.hold is not None and not L.cont:
                            if tok == "cost":
                                L.hold.cell_cost = txt
                            else:
                                L.hold.cell_fv = txt
                if vals and any(t in vals for t in ("cost", "fv")):
                    first_done = True
                if st.grid:
                    c.setStrokeGray(0.65); c.setLineWidth(0.3); c.line(geo.mx, y - h + 1, geo.W - geo.mx, y - h + 1); c.setStrokeGray(0)
                y -= h
            if st.grid:
                c.setStrokeGray(0.65); c.setLineWidth(0.4)
                xs = [geo.mx, geo.W - geo.mx] + [geo.right[t] - geo.colw[t] for t in st.cols]
                for x in xs:
                    c.line(x, tbl_top, x, y)
                c.rect(geo.mx, y, geo.W - 2 * geo.mx, tbl_top - y, stroke=1, fill=0)
                c.setStrokeGray(0)

    def ops(self):
        S = self.f.S
        self.begin("Statement of Operations", sub=f"For the year ended {self.f.period_end:%B} {self.f.period_end.day}, {self.f.period_end.year}", units=True)
        lines = [("head", "Investment income", [None], 0),
                 ("item", "Interest income", [S["interest"]], 1), ("item", "Dividend income", [S["divs"]], 1),
                 ("item", "Other income", [S["oth_inc"]], 1), ("sub", "Total investment income", [S["income"]], 0),
                 ("gap", "", [], 0), ("head", "Expenses", [None], 0),
                 ("item", "Management fee", [S["mgmt"]], 1), ("item", "Professional fees", [S["prof"]], 1),
                 ("item", "Administration fees", [S["admin"]], 1), ("item", "Organization costs", [S["org"]], 1)]
        if S["intexp"]:
            lines.append(("item", "Interest expense", [S["intexp"]], 1))
        lines += [("item", "Other expenses", [S["oth_exp"]], 1), ("sub", "Total expenses", [S["exp"]], 0),
                  ("gap", "", [], 0), ("sub", "Net investment income (loss)", [S["nii"]], 0), ("gap", "", [], 0),
                  ("head", "Realized and unrealized gain (loss) on investments", [None], 0),
                  ("item", "Net realized gain (loss) on investments", [S["R"]], 1),
                  ("item", "Net change in unrealized appreciation (depreciation)", [S["U"]], 1),
                  ("sub", "Net realized and unrealized gain (loss)", [S["R"] + S["U"]], 0), ("gap", "", [], 0),
                  ("total", "Net increase in partners' capital resulting from operations", [S["ops"]], 0)]
        self.table(self.top_y(), [""], lines)

    def changes(self):
        S = self.f.S
        self.begin("Statement of Changes in Partners' Capital", sub=f"For the year ended {self.f.period_end:%B} {self.f.period_end.day}, {self.f.period_end.year}", units=True)
        cap = S["cap"]

        def row(k):
            gp, lp = cap[k]
            return [gp, lp, gp + lp]
        end = [S["end_gp"], S["end_lp"], S["pc"]]
        lines = [("item", "Partners' capital, beginning of year", row("begin"), 0), ("gap", "", [], 0),
                 ("item", "Capital contributions", row("contrib"), 1), ("item", "Capital distributions", row("distr"), 1),
                 ("item", "Net investment income (loss)", row("nii"), 1), ("item", "Net realized gain (loss) on investments", row("R"), 1),
                 ("item", "Net change in unrealized appreciation (depreciation)", row("U"), 1), ("gap", "", [], 0),
                 ("total", "Partners' capital, end of year", end, 0)]
        self.table(self.top_y(), ["General|Partner", "Limited|Partners", "Total"], lines, colw=88)

    def cashflows(self):
        S = self.f.S
        self.begin("Statement of Cash Flows", sub=f"For the year ended {self.f.period_end:%B} {self.f.period_end.day}, {self.f.period_end.year}", units=True)
        lines = [("head", "Cash flows from operating activities", [None], 0),
                 ("item", "Net increase in partners' capital resulting from operations", [S["ops"]], 1),
                 ("item", "Adjustments to reconcile to net cash from operating activities:", [None], 1),
                 ("item", "Net realized gain (loss) on investments", [-S["R"]], 2),
                 ("item", "Net change in unrealized (appreciation) depreciation", [-S["U"]], 2),
                 ("item", "Purchases of investments", [-S["P"]], 2),
                 ("item", "Proceeds from sales and repayments of investments", [S["Sproc"]], 2),
                 ("item", "(Increase) decrease in receivables", [-S["d_recv"]], 2),
                 ("item", "Increase (decrease) in payables and accrued liabilities", [S["d_pay"]], 2),
                 ("sub", "Net cash provided by (used in) operating activities", [S["op_cf"]], 0), ("gap", "", [], 0),
                 ("head", "Cash flows from financing activities", [None], 0),
                 ("item", "Capital contributions", [S["C"]], 1), ("item", "Capital distributions", [-S["D"]], 1)]
        if S["borrow"]:
            lines.append(("item", "Net borrowings under credit facility", [S["borrow"]], 1))
        lines += [("sub", "Net cash provided by (used in) financing activities", [S["fin_cf"]], 0), ("gap", "", [], 0),
                  ("sub", "Net change in cash and cash equivalents", [S["d_cash"]], 0),
                  ("item", "Cash and cash equivalents, beginning of year", [S["cash_begin"]], 0),
                  ("total", "Cash and cash equivalents, end of year", [S["cash"]], 0)]
        self.table(self.top_y(), [""], lines)

    def notes(self):
        f, S, fmt, st = self.f, self.f.S, self.fmt, self.st
        d = f.spec.dims
        ft = d["fund_type"]
        sz = st.size + 1
        title = "Notes to Financial Statements"
        self.begin(title)
        y = [self.top_y()]
        bottom = 56

        def need(h):
            if y[0] - h < bottom:
                self.begin(title + " (continued)")
                y[0] = self.top_y()

        def para(t, bold=False):
            lines = simpleSplit(t, st.bold if bold else st.font, sz, self.W - 2 * st.margin_x)
            need(len(lines) * sz * 1.3 + 6)
            y[0] = self.paragraph(y[0], t, bold=bold, size=sz)

        def tbl(hdrs, lines, colw=88):
            need(len(lines) * (sz + 0.6) * 1.4 + 40)
            y[0] = self.table(y[0], hdrs, lines, colw=colw)

        strat = {"buyout": "control and significant minority buyout investments in middle-market companies",
                 "venture": "venture capital investments in early and growth-stage companies",
                 "credit": "senior and subordinated loans to privately held middle-market borrowers",
                 "fof": "commitments to private investment funds sponsored by third-party managers"}[ft]
        para("1. Organization", True)
        para(f"{f.name} (the Fund) is a Delaware limited partnership formed to make {strat}. {f.gp} serves as the general "
             "partner. The Fund is an investment company for purposes of financial reporting under Accounting Standards "
             "Codification Topic 946, Financial Services - Investment Companies.")
        para("2. Significant accounting policies", True)
        para("The financial statements are prepared in accordance with U.S. generally accepted accounting principles. "
             "Investments are carried at fair value, and changes in fair value are reported in the statement of operations. "
             "Interest income is recognized on an accrual basis. No provision for income taxes is made because each partner "
             "reports its share of income and loss separately. The preparation of financial statements requires estimates, and "
             "actual results could differ.")
        para("3. Fair value measurements", True)
        para("Fair value is the price that would be received to sell an asset in an orderly transaction between market "
             "participants. Level 1 inputs are quoted prices in active markets. Level 2 inputs are observable other than "
             "quoted prices. Level 3 inputs are unobservable and reflect the general partner's own assumptions. "
             "The following table summarizes investments by level as of the reporting date.")
        lv = S["levels"]
        order = [a for a in CLASS_ORDER if a in lv]
        lines = [("head", "", [None] * 4, 0)]
        lines = []
        tots = [0, 0, 0, 0]
        nav = 0
        for a in order:
            r = lv[a]
            row = [r["1"], r["2"], r["3"], r["1"] + r["2"] + r["3"]]
            if ft == "fof":
                nav += r["NAV"]
                row = [0, 0, 0, 0]
            lines.append(("item", CLASS_HEAD[a], row, 0))
            tots = [t + x for t, x in zip(tots, row)]
        if ft == "fof":
            lines.append(("item", "Investments measured at net asset value (a)", [None, None, None, nav], 0))
            tots[3] += nav
        lines.append(("total", "Total investments", tots, 0))
        assert tots[3] == S["total_fv"]
        tbl(["Level 1", "Level 2", "Level 3", "Total"], lines, colw=74)
        if ft == "fof":
            para("(a) In accordance with ASC 820, investments in investee funds measured at net asset value as a practical "
                 "expedient are not classified in the fair value hierarchy.")
        if f.fx:
            para("4. Foreign currency", True)
            para("Assets and liabilities denominated in foreign currencies are translated into U.S. dollars at the "
                 "rates below. The table shows the fair value of such investments in local currency and in U.S. dollars.")
            lines = [("item", f"{ccy} at {v['rate']:.4f}", [v["local"], v["usd"]], 0) for ccy, v in f.fx.items()]
            tbl(["Local currency|(units)", "U.S. dollars"], lines, colw=100)
        para("5. Related party transactions", True)
        para(f"The Fund pays {f.gp}'s affiliate a management fee, which was {fmt.plain(S['mgmt'])} for the year. "
             f"Of this amount, {fmt.plain(S['mfp'])} was payable at year end.")
        para("6. Commitments and contingencies", True)
        para(f"Limited partners have committed {fmt.plain(S['commitments'])} in total. The Fund had unfunded commitments to "
             f"{'investee funds' if ft == 'fof' else 'portfolio companies'} of {fmt.plain(S['unfunded'])}." +
             (f" The Fund had {fmt.plain(S['debt'])} outstanding under its credit facility." if S["debt"] else ""))
        para("7. Financial highlights", True)
        lines = [("item", "Total return", [pct_txt(S["total_return"])], 0),
                 ("item", "Ratio of expenses to average partners' capital", [pct_txt(S["exp_ratio"])], 0),
                 ("item", "Ratio of net investment income (loss) to average partners' capital", [pct_txt(S["nii_ratio"])], 0)]
        tbl([""], lines)
        para("8. Subsequent events", True)
        para(f"Management evaluated subsequent events through {f.report_date:%B} {f.report_date.day}, {f.report_date.year}, the date the "
             "financial statements were available to be issued, and noted no events requiring disclosure.")


# ----------------------------------------------------------------------------
# Document assembly
# ----------------------------------------------------------------------------
def render_pdf(fund: Fund, pages, geo, st, path_or_buf, total_pages=None) -> int:
    r = Renderer(fund, st, path_or_buf, total_pages)
    r.cover(); r.audit_report(); r.sal()
    r.soi(pages, geo)
    r.ops(); r.changes(); r.cashflows(); r.notes()
    r.c.showPage(); r.c.save()
    return r.n


SOI_START = 4


def make_doc(spec: Spec, pdf_path: Path):
    st = STYLES[spec.dims["style"]]
    lo, hi = LENGTH_PAGES[spec.dims["length"]]
    geo = soi_geom(st)
    if "dense" in spec.flags:
        st = Style(**{**st.__dict__, "size": st.size * 0.8})
    n = {"short": 12, "medium": 55, "long": 150}[spec.dims["length"]]
    if "dense" in spec.flags:
        n = 20

    def attempt(n):
        fund = build_fund(spec, n)
        lines = build_soi_lines(fund, st)
        pages = layout_soi(lines, st, geo)
        return fund, lines, pages

    fund, lines, pages = attempt(n)
    if "dense" in spec.flags:
        while len(pages) == 1:
            n += 1
            fund, lines, pages = attempt(n)
        n -= 1
        fund, lines, pages = attempt(n)
    else:
        for _ in range(40):
            if lo <= len(pages) <= hi:
                break
            step = max(1, n // 6)
            n = n - step if len(pages) > hi else n + step
            n = max(4, n)
            fund, lines, pages = attempt(n)
        else:
            raise RuntimeError(f"{spec.doc_id}: cannot hit {lo}-{hi} pages (got {len(pages)})")
    for pi, items in enumerate(pages):
        for L in items:
            if L.hold is not None and not L.cont:
                L.hold.page = SOI_START + pi
    buf = io.BytesIO()
    total = render_pdf(fund, pages, geo, st, buf)
    render_pdf(fund, pages, geo, st, str(pdf_path), total)
    return fund, st, pages, total


# ----------------------------------------------------------------------------
# Scanned variant
# ----------------------------------------------------------------------------
def scan_pdf(path: Path, seed: int, strong: bool, dpi: int = 150):
    import fitz
    from PIL import Image, ImageFilter
    rng = random.Random(seed)
    src = fitz.open(str(path))
    out = fitz.open()
    for page in src:
        pix = page.get_pixmap(dpi=dpi, colorspace=fitz.csGRAY)
        img = Image.frombytes("L", (pix.width, pix.height), pix.samples)
        ang = rng.uniform(0.6, 1.6) * rng.choice([-1, 1]) * (1.8 if strong else 1.0)
        img = img.rotate(ang, resample=Image.BICUBIC, fillcolor=250)
        noise = Image.frombytes("L", img.size, rng.randbytes(img.size[0] * img.size[1]))
        lo = 150 if strong else 205
        noise = noise.point(lambda p: lo + (p * (255 - lo)) // 255)
        from PIL import ImageChops
        img = ImageChops.multiply(img, noise).filter(ImageFilter.GaussianBlur(0.7 if strong else 0.5))
        b = io.BytesIO()
        img.save(b, "JPEG", quality=55 if strong else 70)
        np_ = out.new_page(width=page.rect.width, height=page.rect.height)
        np_.insert_image(np_.rect, stream=b.getvalue())
    src.close()
    out.set_metadata({})
    out.save(str(path), garbage=3, deflate=True)


# ----------------------------------------------------------------------------
# Ground truth
# ----------------------------------------------------------------------------
def money(v: int, raw: str, ) -> dict:
    return {"value": v, "raw": raw}


def ground_truth(fund: Fund, st: Style, pages, total_pages) -> dict:
    spec, S, d = fund.spec, fund.S, fund.spec.dims
    hier = d["hierarchy"]
    visible = ["company_name", "instrument_type", "total_cost", "fair_value"]
    if hier == "geo_sector":
        visible += ["sector", "geography"]
    elif hier == "sector":
        visible += ["sector"]
    fmt = Fmt(d["numfmt"])
    holdings = []
    for h in fund.holdings:
        row = {"company_name": h.company, "instrument_type": h.instrument}
        if "sector" in visible:
            row["sector"] = h.sector
        if "geography" in visible:
            row["geography"] = h.geography
        row["total_cost"] = money(h.cost, h.cell_cost)
        row["fair_value"] = money(h.fv, h.cell_fv)
        row["source"] = {"page": h.page}
        holdings.append(row)
    soi_pages = list(range(SOI_START, SOI_START + len(pages)))
    holdings_target = {
        "holdings": holdings,
        "totals": {
            "soiPages": soi_pages,
            "totalCost": money(S["total_cost"], fmt.txt(S["total_cost"])),
            "totalFairValue": money(S["total_fv"], fmt.txt(S["total_fv"])),
            "totalPartnersCapital": money(S["pc"], fmt.txt(S["pc"])),
        },
    }
    dom = {}
    for h in fund.holdings:
        dom[h.geography] = dom.get(h.geography, 0) + h.fv
    fund_attrs = {
        "fund_name": fund.name,
        "general_partner": fund.gp,
        "audit_firm": fund.auditor,
        "accounting_method": "U.S. GAAP",
        "fund_type": FUND_SECTOR[d["fund_type"]],
        "period_end": fund.period_end.isoformat(),
        "total_partners_capital": S["pc"],
        "total_investments_fair_value": S["total_fv"],
        "geography": max(dom, key=dom.get),
        "fund_status": spec.status,
        "valuation_logic": "FairValue",
    }
    sub = []
    for sec in sorted({h.sector for h in fund.holdings}):
        rows = [h for h in fund.holdings if h.sector == sec]
        sub.append({"sector": sec, "cost": sum(h.cost for h in rows), "fair_value": sum(h.fv for h in rows),
                    "pct_of_partners_capital": round(sum(h.fv for h in rows) / S["pc"], 6)})
    meta = {
        "doc_id": spec.doc_id,
        "pdf": f"{spec.doc_id}.pdf",
        "generator": "autodoc_etl/evals/synth/generate.py",
        "seed": spec.seed,
        "dimensions": {**d, "scanned": "scan" in spec.flags, "orientation_soi": "landscape" if st.soi_landscape else "portrait",
                       "flags": sorted(spec.flags)},
        "edge_case": spec.edge,
        "units": fmt.div,
        "units_label": UNIT_NAME[d["numfmt"]] or "dollars",
        "text_layer": "scan" not in spec.flags,
        "page_count": total_pages,
        "soi_page_count": len(pages),
        "expected_row_count": len(holdings),
        "visible_fields": visible,
        "page_numbering": "1-based physical page index",
        "statements": {k: S[k] for k in ("total_cost", "total_fv", "cash", "assets", "liab", "pc", "income", "exp", "nii", "R", "U", "ops")},
        "soi_sector_subtotals": sub,
        "fx": fund.fx,
        "fair_value_levels": {h.asset_class: None for h in []} or S["levels"],
        "note_holding_levels": [h.level for h in fund.holdings],
    }
    return {"holdings": holdings_target, "fund_attrs": fund_attrs, "meta": meta}


# ----------------------------------------------------------------------------
# Spec selection and main
# ----------------------------------------------------------------------------
def make_specs(seed: int) -> list[Spec]:
    rng = random.Random(seed * 7919 + 1)
    rows = pairwise(rng)
    rows.sort(key=lambda r: tuple(r[k] for k in DIMS))
    specs = []
    for i, r in enumerate(rows):
        flags = set() if r["extras"] == "none" else {r["extras"]}
        did = f"synth-{i + 1:02d}-{r['style'].split('_')[0]}-{r['fund_type']}-{r['hierarchy']}"
        specs.append(Spec(did, r, flags, seed * 100000 + i))
    seen = set()
    for s in specs:
        k = s.dims["style"]
        if k not in seen and k != "wide_typewriter" and s.dims["length"] != "long":
            s.flags.add("scan"); seen.add(k)
    base = len(specs)
    edge = [
        Spec("edge-1-scanned-fof-multicurrency", {"style": "boxed_grid", "hierarchy": "geo_sector", "numfmt": "thousands",
             "length": "medium", "fund_type": "fof", "extras": "multicurrency"},
             {"multicurrency", "footnotes", "scan", "strong_scan"}, seed * 100000 + base,
             "Heavily degraded scan (about +-3 degree skew, strong noise) of a landscape fund-of-funds SOI with "
             "multi-currency investees, footnote markers on names, geography/sector/company/instrument continuation headers."),
        Spec("edge-2-negatives-wrapped-flat", {"style": "wide_typewriter", "hierarchy": "flat", "numfmt": "millions",
             "length": "long", "fund_type": "credit", "extras": "none"},
             {"derivatives", "wrap_names"}, seed * 100000 + base + 1,
             "Flat SOI where company and instrument share one string ('Company, Instrument'), very long names that wrap "
             "to 2-3 lines, parenthesised negative fair values on derivatives, dash zeros, one-decimal 'in millions' "
             "amounts, dotted leaders, a mixed shares/principal column.", status="in wind-down"),
        Spec("edge-3-dense-duplicates", {"style": "modern_sans", "hierarchy": "geo_sector", "numfmt": "dollars_first",
             "length": "short", "fund_type": "venture", "extras": "footnotes"},
             {"footnotes", "dense", "dup_names"}, seed * 100000 + base + 2,
             "A single crammed 6pt page SOI. The same company/instrument pair appears in several geography blocks with "
             "different amounts (identity must include context), with footnote markers on names and instruments."),
    ]
    gap = [
        Spec("gap-1-scan-wide-venture-sector", {"style": "wide_typewriter", "hierarchy": "sector", "numfmt": "dollars_first",
             "length": "short", "fund_type": "venture", "extras": "none"}, {"scan"}, seed * 100000 + base + 3),
        Spec("gap-2-scan-classic-venture-long-millions", {"style": "classic_serif", "hierarchy": "geo_sector",
             "numfmt": "millions", "length": "long", "fund_type": "venture", "extras": "footnotes"},
             {"footnotes", "scan"}, seed * 100000 + base + 4),
    ]
    return specs + edge + gap


FAMILIES = [(lp_schedule, lp_schedule.make_lp_specs), (trust_portfolio, trust_portfolio.make_tr_specs),
            (audited, audited.make_au_specs)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="corpus")
    ap.add_argument("--gt", default=None, help="ground truth dir (default: <out>/../gt)")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--only", default=None)
    a = ap.parse_args()
    out = Path(a.out)
    gtdir = Path(a.gt) if a.gt else out.parent / "gt"
    out.mkdir(parents=True, exist_ok=True)
    gtdir.mkdir(parents=True, exist_ok=True)
    for s in make_specs(a.seed):
        if a.only and a.only not in s.doc_id:
            continue
        pdf = out / f"{s.doc_id}.pdf"
        fund, st, pages, total = make_doc(s, pdf)
        gt = ground_truth(fund, st, pages, total)
        if "scan" in s.flags:
            scan_pdf(pdf, s.seed, "strong_scan" in s.flags)
        (gtdir / f"{s.doc_id}.json").write_text(json.dumps(gt, indent=1))
        print(f"{s.doc_id}: {total} pages, SOI {len(pages)}, {len(fund.holdings)} rows")
    for s in dense_cn.make_cn_specs(a.seed):
        if a.only and a.only not in s.doc_id:
            continue
        pdf = out / f"{s.doc_id}.pdf"
        gt, total, npages, nrows = dense_cn.make_doc(s, pdf)
        if "scan" in s.flags:
            scan_pdf(pdf, s.seed, False, dpi=dense_cn.SCAN_DPI)
        (gtdir / f"{s.doc_id}.json").write_text(json.dumps(gt, indent=1, ensure_ascii=False))
        print(f"{s.doc_id}: {total} pages, SOI {npages}, {nrows} rows")
    for mod, make_specs_ in FAMILIES:
        for s in make_specs_(a.seed):
            if a.only and a.only not in s.doc_id:
                continue
            pdf = out / f"{s.doc_id}.pdf"
            gt, total, npages, nrows = mod.make_doc(s, pdf)
            if s.dims["scanned"]:
                scan_pdf(pdf, s.seed, False)
            (gtdir / f"{s.doc_id}.json").write_text(json.dumps(gt, indent=1, ensure_ascii=False))
            print(f"{s.doc_id}: {total} pages, target {npages}, {nrows} rows")


if __name__ == "__main__":
    main()
