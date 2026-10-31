"""Shared pieces for the real-world-looking families (lp_schedule.py, trust_portfolio.py, audited.py).

Every name here is invented. Each family module owns its data model, layout and ground truth; this module only holds
word lists, number formatting, page chrome and the two-pass render that learns the page count.
"""
from __future__ import annotations

import datetime as dt
import io
import random
from dataclasses import dataclass, field

from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas

FOOTER = "SYNTHETIC TEST DOCUMENT"
LETTER, A4 = (612.0, 792.0), (595.0, 842.0)
LETTER_L, A4_L = (792.0, 612.0), (842.0, 595.0)

GP_WORDS = ["Ashcombe", "Barrowdale", "Calloway", "Dunstable", "Elmridge", "Farrowgate", "Glenholm", "Hollisbrook",
            "Inchcape", "Juniper Vale", "Kettering Row", "Larchmont", "Maidstone", "Netherby", "Orchard Bay", "Pennick",
            "Quarrington", "Redwater", "Stonecastle", "Tidewell", "Upton Ferris", "Varrow", "Wilmcote", "Yardley Mill",
            "Abernook", "Brackwater", "Coldharbour", "Dewsbury Hall", "Eastling", "Foxcote", "Gorsefield", "Hatherleigh",
            "Ivybridge", "Kilnsey", "Lowther", "Moorcroft", "Northwick", "Ottery", "Polgarth", "Rushmere", "Saltcote",
            "Thrapston", "Ullesthorpe", "Vellacott", "Wraxall", "Ashwell", "Brockhurst", "Cranmore", "Dalbury",
            "Edgecott", "Fennimore", "Grisedale", "Harwood Lane", "Isleworth", "Kemberton", "Lynford", "Marchbank",
            "Nantwell", "Overcombe", "Pickwell"]
KINDS = {
    "PE": ["Capital Partners", "Equity Partners", "Buyout Fund", "Growth Partners", "Senior Equity", "Ventures",
           "Co-Investment Fund", "Mid-Market Fund", "Opportunities Fund"],
    "RE": ["Real Estate Partners", "Property Fund", "Realty Income Fund", "Real Estate Opportunity Fund"],
    "IN": ["Infrastructure Fund", "Energy Transition Partners", "Infrastructure Partners"],
    "AC": ["Direct Lending Fund", "Senior Debt Fund", "Credit Opportunities Fund", "Mezzanine Partners"],
    "NR": ["Agri Fund", "Timberland Partners", "Natural Resources Fund", "Permanent Crops Fund"],
}
ROMAN = ["I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII", "XIV", "XV", "XVI"]
AUDITORS = [("Harrow & Lyle LLP", "Chicago, Illinois"), ("Pemberton Quill LLP", "Boston, Massachusetts"),
            ("Askew, Rane & Co. LLP", "New York, New York"), ("Doverell & Marsh LLP", "San Francisco, California"),
            ("Tallis Greer LLP", "Dallas, Texas"), ("Wexcombe Hale LLP", "Atlanta, Georgia")]
UK_AUDITORS = [("Hesketh Moray LLP", "Edinburgh"), ("Brantwood & Clegg LLP", "London")]
PERIOD_ENDS = [dt.date(2024, 12, 31), dt.date(2025, 6, 30), dt.date(2025, 9, 30), dt.date(2025, 12, 31)]


def wchoice(rng: random.Random, items, weights):
    return rng.choices(items, weights=weights, k=1)[0]


def fund_name(rng: random.Random, cls: str, used: set, lp: bool = False) -> str:
    for _ in range(500):
        name = f"{rng.choice(GP_WORDS)} {rng.choice(KINDS[cls])}"
        if rng.random() < 0.8:
            name += f" {rng.choice(ROMAN)}"
        if lp and rng.random() < 0.5:
            name += ", L.P."
        if name not in used:
            used.add(name)
            return name
    raise RuntimeError("fund names exhausted")


def rg(x: float, g: int) -> int:
    """Round to the printed granularity, so the printed figure times the unit is exactly the GT value."""
    return int(round(x / g)) * g


def commas(n: int) -> str:
    return f"{n:,}"


def num_txt(v: int, div: int, dash: str = "-", neg: str = "paren", decimals: int = 0) -> str:
    """Printed amount. `v` is whole currency units and already a multiple of `div / 10**decimals`."""
    if v == 0:
        return dash
    q = abs(v) / div
    s = f"{q:,.{decimals}f}"
    if v < 0:
        return f"({s})" if neg == "paren" else f"-{s}"
    return s


def date_us(d: dt.date) -> str:
    return f"{d.month}/{d.day}/{d.year}"


def tw(s: str, font: str, size: float) -> float:
    return stringWidth(s, font, size)


@dataclass
class Pen:
    """A canvas with the page chrome every family shares: the synthetic footer on each page and a page counter."""
    c: canvas.Canvas
    size: tuple
    n: int = 1
    total: int | None = None
    footer_font: str = "Helvetica"
    marks: dict = field(default_factory=dict)

    @property
    def w(self):
        return self.size[0]

    @property
    def h(self):
        return self.size[1]

    def text(self, x, y, s, font="Helvetica", size=8.0, align="l", color=(0, 0, 0)):
        self.c.setFont(font, size)
        self.c.setFillColorRGB(*color)
        if align == "r":
            self.c.drawRightString(x, y, s)
        elif align == "c":
            self.c.drawCentredString(x, y, s)
        else:
            self.c.drawString(x, y, s)
        self.c.setFillColorRGB(0, 0, 0)

    def rect(self, x, y, w, h, fill, stroke=None, lw=0.5):
        self.c.setFillColorRGB(*fill)
        if stroke:
            self.c.setStrokeColorRGB(*stroke)
            self.c.setLineWidth(lw)
        self.c.rect(x, y, w, h, fill=1, stroke=1 if stroke else 0)
        self.c.setFillColorRGB(0, 0, 0)
        self.c.setStrokeColorRGB(0, 0, 0)

    def line(self, x0, y, x1, lw=0.4, color=(0, 0, 0), y1=None):
        self.c.setStrokeColorRGB(*color)
        self.c.setLineWidth(lw)
        self.c.line(x0, y, x1, y if y1 is None else y1)
        self.c.setStrokeColorRGB(0, 0, 0)

    def footer(self):
        self.text(self.w / 2, 12, FOOTER, self.footer_font, 6.0, "c", (0.4, 0.4, 0.4))

    def next_page(self, pagesize=None):
        self.footer()
        self.c.showPage()
        self.n += 1
        if pagesize is not None:
            self.size = pagesize
            self.c.setPageSize(pagesize)

    def finish(self):
        self.footer()
        self.c.save()
        return self.n


def _canvas(target, pagesize, title):
    c = canvas.Canvas(target, pagesize=pagesize, invariant=1)
    c.setTitle(title + " - synthetic")
    c.setAuthor("autodoc_etl synthetic corpus")
    return c


def two_pass(render, path, pagesize, title: str) -> int:
    """Render once to learn the page count (for "Page n of N"), then for real. `render(pen)` must be deterministic."""
    total = render(Pen(_canvas(io.BytesIO(), pagesize, title), pagesize))
    assert render(Pen(_canvas(str(path), pagesize, title), pagesize, total=total)) == total
    return total


def money(v: int | None, raw: str) -> dict:
    return {"value": v, "raw": raw}
