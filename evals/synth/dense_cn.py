"""dense_cn house style: very dense holdings schedules modelled on Chinese PE evergreen funds (landscape, 6.2pt,
10-13 columns, English plus Chinese names, RMB amounts, optional USD holdings translated into RMB).

Imported by generate.py. Uses its own RNG streams (seeded per document), so it cannot perturb the other styles.
All entities are fictitious.
"""
from __future__ import annotations

import datetime as dt
import io
import math
import random
import re
from dataclasses import dataclass, field
from pathlib import Path

from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas

FOOTER = "SYNTHETIC TEST DOCUMENT"
ZH = "STSong-Light"
pdfmetrics.registerFont(UnicodeCIDFont(ZH))

PAGE = (842.0, 595.0)
MX = 22.0
BODY = 6.2
ROW_H = 8.1
SOI_START = 2
CJK_RE = re.compile(r"([　-〿一-鿿＀-￯]+)")

UNITS = {
    "rmb_thousands": {"mult": 1000, "dec": 0, "en": "RMB'000", "zh": "人民币千元"},
    "rmb_wan": {"mult": 10000, "dec": 2, "en": "RMB 10,000", "zh": "人民币万元"},
}
USD_RATE = {"2024-12-31": 7.2993, "2025-06-30": 7.1636, "2025-09-30": 7.1190, "2025-12-31": 7.0288}

PREFIX = [("Ruiyu", "瑞宇"), ("Hanqi", "瀚启"), ("Zhenxi", "臻熙"), ("Lanxu", "岚旭"), ("Yuncheng", "云澄"),
          ("Boyan", "博衍"), ("Tianxu", "天旭"), ("Mingzhe", "明喆"), ("Qiyuan", "启元"), ("Shuhang", "舒航"),
          ("Chengfeng", "承锋"), ("Weiheng", "维衡"), ("Xinyao", "昕曜"), ("Jinglan", "璟澜"), ("Haoran", "皓然"),
          ("Zhuoyue", "卓越"), ("Fengrui", "峰锐"), ("Linyuan", "霖源"), ("Dingshi", "鼎石"), ("Yichen", "屹辰"),
          ("Kaiwei", "凯威"), ("Pengzhi", "鹏智"), ("Shengtai", "晟泰"), ("Yunhe", "韵和"), ("Zeyu", "泽宇"),
          ("Anjie", "安杰"), ("Bolin", "柏霖"), ("Cuiheng", "翠衡"), ("Dongxuan", "东轩"), ("Enxi", "恩熙"),
          ("Fuyao", "福曜"), ("Guanlan", "观澜"), ("Huaxu", "华煦"), ("Jiaheng", "嘉珩"), ("Kunlun", "坤仑"),
          ("Liangyi", "梁谊"), ("Moyun", "墨筠"), ("Nuoda", "诺达"), ("Qingzhuo", "清卓"), ("Ruoshan", "若杉"),
          ("Sihai", "思海"), ("Taiyuan", "泰源"), ("Wenjun", "文骏"), ("Xiangrui", "祥睿"), ("Yaoguang", "耀光")]
INDUSTRIES = [
    ("Semiconductors", "半导体", [("Semiconductor", "半导体"), ("Photonics", "光电"), ("Microelectronics", "微电子"), ("Chip Design", "芯片设计")]),
    ("Biopharma", "生物医药", [("Biopharma", "生物医药"), ("Biotech", "生物科技"), ("Therapeutics", "制药"), ("Genomics", "基因")]),
    ("New energy", "新能源", [("New Energy", "新能源"), ("Battery", "电池"), ("Solar", "光伏"), ("Energy Storage", "储能")]),
    ("Advanced manufacturing", "先进制造", [("Intelligent Equipment", "智能装备"), ("Precision Machinery", "精密机械"), ("Robotics", "机器人"), ("Automation", "自动化")]),
    ("Enterprise services", "企业服务", [("Software", "软件"), ("Cloud", "云计算"), ("Data", "数据"), ("Information Technology", "信息技术")]),
    ("Consumer", "消费", [("Foods", "食品"), ("Brands", "品牌"), ("Retail", "零售"), ("Home Furnishing", "家居")]),
    ("Medical devices", "医疗器械", [("Medical Devices", "医疗器械"), ("Diagnostics", "诊断"), ("Imaging", "影像"), ("Surgical", "手术")]),
    ("New materials", "新材料", [("New Materials", "新材料"), ("Advanced Ceramics", "先进陶瓷"), ("Composites", "复合材料"), ("Specialty Chemicals", "特种化工")]),
    ("Fintech", "金融科技", [("Fintech", "金融科技"), ("Payment", "支付"), ("Credit Technology", "信用科技"), ("Risk Management", "风控")]),
    ("Logistics", "物流", [("Logistics", "物流"), ("Supply Chain", "供应链"), ("Cold Chain", "冷链"), ("Warehousing", "仓储")]),
]
FUND_IND = ("Fund investments", "基金投资")
SUFFIX = [("Co., Ltd.", "有限公司"), ("Group Co., Ltd.", "集团有限公司"), ("Holdings Co., Ltd.", "控股有限公司")]
CITIES = [("Shanghai", 14), ("Beijing", 12), ("Shenzhen, Guangdong", 12), ("Hangzhou, Zhejiang", 9), ("Suzhou, Jiangsu", 9),
          ("Nanjing, Jiangsu", 5), ("Chengdu, Sichuan", 5), ("Hefei, Anhui", 4), ("Wuhan, Hubei", 4),
          ("Guangzhou, Guangdong", 5), ("Xi'an, Shaanxi", 3), ("Tianjin", 3), ("Ningbo, Zhejiang", 3)]
OFFSHORE = ["Hong Kong", "Singapore", "Cayman Islands"]
STATUS = {
    "unlisted": ("Unlisted equity investments", "非上市股权投资"),
    "listed": ("Listed equity investments (lock-up)", "上市股权投资（限售期内）"),
    "fund": ("Fund investments", "基金投资"),
}
STATUS_ORDER = ["unlisted", "listed", "fund"]
UNLISTED_INSTR = [("Ordinary shares", 5), ("Preferred shares", 5), ("Convertible bonds", 2)]
UNLISTED_VAL = [("Market comps", 3), ("DCF", 2), ("Recent round", 4), ("OPM", 1)]
FUND_WORD = [("Qinghe", "清禾"), ("Hengyuan", "衡远"), ("Zhaoxin", "昭欣"), ("Luoyang", "洛扬"), ("Tongshi", "同石")]
GP_FUND = ("Evergreen Growth Opportunities Fund", "长青成长机遇基金")
AUDITORS = [("Yuanheng Dalu CPAs LLP", "远衡达陆会计师事务所（特殊普通合伙）"),
            ("Zhonghe Anlan CPAs LLP", "中合安澜会计师事务所（特殊普通合伙）"),
            ("Shengyi Hongtai CPAs LLP", "盛毅宏泰会计师事务所（特殊普通合伙）")]
ZH_NUM = "一二三四五六七八九"
PERIOD_ENDS = [dt.date(2024, 12, 31), dt.date(2025, 6, 30), dt.date(2025, 9, 30), dt.date(2025, 12, 31)]


# ----------------------------------------------------------------------------
# Specs
# ----------------------------------------------------------------------------
@dataclass
class CnSpec:
    doc_id: str
    dims: dict
    flags: set
    seed: int


def make_cn_specs(seed: int) -> list[CnSpec]:
    base = seed * 100000 + 5000

    def D(h, n, ln, ex):
        return {"style": "dense_cn", "hierarchy": h, "numfmt": n, "length": ln, "fund_type": "evergreen", "extras": ex}

    rows = [
        ("cn-01-text-short-industry", D("industry", "rmb_thousands", "short", "none"), {"zebra"}),
        ("cn-02-text-long-listing-wan", D("listing_status", "rmb_wan", "long", "none"), set()),
        ("cn-03-text-long-industry-mixed", D("industry", "rmb_thousands", "long", "multicurrency"), {"multicurrency", "hairline"}),
        ("cn-04-scan-short-industry-mixed", D("industry", "rmb_thousands", "short", "multicurrency"), {"multicurrency", "zebra", "scan"}),
        ("cn-05-scan-long-listing", D("listing_status", "rmb_thousands", "long", "none"), {"hairline", "scan"}),
    ]
    return [CnSpec(i, d, f, base + k) for k, (i, d, f) in enumerate(rows)]


# ----------------------------------------------------------------------------
# Data model
# ----------------------------------------------------------------------------
@dataclass
class H:
    en: str
    zh: str
    industry: str
    industry_zh: str
    status: str
    instr: str
    city: str
    date: dt.date
    pct_eq: float
    cost: int
    fv: int
    method: str
    level: str
    ccy: str = "CNY"
    page: int = 0
    no: int = 0

    @property
    def unreal(self):
        return self.fv - self.cost


class Fmt:
    def __init__(self, numfmt):
        u = UNITS[numfmt]
        self.mult, self.dec, self.en, self.zh = u["mult"], u["dec"], u["en"], u["zh"]
        self.gran = self.mult // (10 ** self.dec)

    def txt(self, v: int) -> str:
        if v == 0:
            return "-"
        s = f"{abs(v) / self.mult:,.{self.dec}f}"
        return f"({s})" if v < 0 else s


def rg(x, g):
    return int(round(x / g)) * g


def pct2(p):
    return "-" if abs(p) < 5e-7 else (f"({abs(p) * 100:.2f})" if p < 0 else f"{p * 100:.2f}")


def wchoice(rng, items):
    return rng.choices([i[0] for i in items], weights=[i[1] for i in items], k=1)[0]


def build(spec: CnSpec, n: int):
    rng = random.Random(spec.seed)
    d = spec.dims
    fm = Fmt(d["numfmt"])
    g = fm.gran
    mixed = "multicurrency" in spec.flags
    pe = rng.choice(PERIOD_ENDS)
    rate = USD_RATE[pe.isoformat()]
    T = n * rng.uniform(14e6, 40e6)
    names, hs = set(), []
    for _ in range(n):
        r = rng.random()
        status = "unlisted" if r < 0.74 else ("listed" if r < 0.90 else "fund")
        ccy = "USD" if mixed and rng.random() < 0.22 else "CNY"
        city = rng.choice(OFFSHORE) if ccy == "USD" else wchoice(rng, CITIES)
        if status == "fund":
            ind, indz = FUND_IND
            while True:
                pe_, pz = rng.choice(PREFIX)
                k = rng.randrange(1, 9)
                en = f"{pe_} {rng.choice(['Growth', 'Venture', 'Industry', 'Innovation'])} Fund {['I','II','III','IV','V','VI','VII','VIII'][k-1]}, L.P."
                if en not in names:
                    break
            kind = en.split()[1]
            zh = f"{pz}{ {'Growth': '成长', 'Venture': '创投', 'Industry': '产业', 'Innovation': '创新'}[kind]}基金{ZH_NUM[k-1]}期（有限合伙）"
            instr = "LP interest"
            method, level = rng.choice([("NAV", "L2"), ("NAV", "L2"), ("NAV", "L3")])
        else:
            ind, indz, nouns = rng.choice(INDUSTRIES)
            while True:
                pe_, pz = rng.choice(PREFIX)
                ne, nz = rng.choice(nouns)
                se, sz = rng.choice(SUFFIX)
                en = f"{pe_} {ne} {se}"
                if en not in names:
                    break
            zh = f"{pz}{nz}{sz}"
            if status == "listed":
                instr, method, level = "Listed shares", "Quoted less DLOM", "L2"
            else:
                instr = wchoice(rng, UNLISTED_INSTR)
                method, level = wchoice(rng, UNLISTED_VAL), "L3"
        names.add(en)
        w = rng.lognormvariate(0, 0.8)
        cost = max(g, rg(T / n * w * rng.lognormvariate(0, 0.35), g))
        m = {"unlisted": rng.lognormvariate(0.2, 0.6), "listed": max(0.3, rng.gauss(1.5, 0.7)),
             "fund": max(0.5, rng.gauss(1.12, 0.25))}[status]
        fv = max(g, rg(cost * m, g))
        q = rng.random()
        if status != "fund" and q < 0.04:
            fv = 0
        elif q < 0.10:
            fv = cost
        yr = rng.randint(2016, 2025)
        date = dt.date(yr, rng.randint(1, 12), rng.randint(1, 28))
        if date > pe:
            date = dt.date(pe.year - 1, date.month, date.day)
        pct_eq = 0.0 if fv == 0 and status != "fund" and rng.random() < 0.0 else (
            rng.uniform(0.002, 0.03) if status == "listed" else rng.uniform(0.01, 0.35) if status == "unlisted"
            else rng.uniform(0.02, 0.2))
        hs.append(H(en, zh, ind, indz, status, instr, city, date, round(pct_eq, 4), cost, fv, method, level, ccy))
    ind_order = [i[0] for i in INDUSTRIES] + [FUND_IND[0]]
    if d["hierarchy"] == "industry":
        hs.sort(key=lambda h: (ind_order.index(h.industry), h.en))
    else:
        hs.sort(key=lambda h: (STATUS_ORDER.index(h.status), ind_order.index(h.industry), h.en))
    for i, h in enumerate(hs, 1):
        h.no = i
    T_fv = sum(h.fv for h in hs)
    cash = max(g, rg(T_fv * rng.uniform(0.03, 0.10), g))
    recv = max(g, rg(T_fv * rng.uniform(0.004, 0.02), g))
    mfp = max(g, rg(T_fv * rng.uniform(0.004, 0.01), g))
    oth = max(g, rg(T_fv * rng.uniform(0.001, 0.004), g))
    S = {"total_cost": sum(h.cost for h in hs), "total_fv": T_fv, "cash": cash, "recv": recv,
         "assets": T_fv + cash + recv, "mfp": mfp, "oth": oth, "liab": mfp + oth}
    S["na"] = S["assets"] - S["liab"]
    fx = {}
    if mixed:
        usd = sum(h.fv for h in hs if h.ccy == "USD")
        fx["USD"] = {"rate": rate, "rmb": usd, "local": int(round(usd / rate))}
    fund_w = rng.choice(FUND_WORD)
    aud = rng.choice(AUDITORS)
    info = {
        "name": f"{fund_w[0]} {GP_FUND[0]} (RMB), L.P.", "name_zh": f"{fund_w[1]}{GP_FUND[1]}（人民币）合伙企业（有限合伙）",
        "gp": f"{fund_w[0]} Capital Management Co., Ltd.", "gp_zh": f"{fund_w[1]}资本管理有限公司",
        "auditor": aud[0], "auditor_zh": aud[1], "pe": pe, "rate": rate,
    }
    return hs, S, fx, fm, info


# ----------------------------------------------------------------------------
# Mixed Latin/CJK text
# ----------------------------------------------------------------------------
def runs(s):
    return [(bool(CJK_RE.fullmatch(p)), p) for p in CJK_RE.split(s) if p]


def tw(s, size, latin="Helvetica"):
    return sum(stringWidth(p, ZH if z else latin, size) for z, p in runs(s))


def draw(c, x, y, s, size, latin="Helvetica", align="l"):
    w = tw(s, size, latin)
    if align == "r":
        x -= w
    elif align == "c":
        x -= w / 2
    for z, p in runs(s):
        f = ZH if z else latin
        c.setFont(f, size)
        c.drawString(x, y, p)
        x += stringWidth(p, f, size)


def wrap(s, size, maxw, latin="Helvetica"):
    units = []
    for z, p in runs(s):
        units += list(p) if z else [w for w in re.split(r"( )", p) if w != ""]
    out, cur = [], ""
    for u in units:
        if cur and tw(cur + u, size, latin) > maxw and u != " ":
            out.append(cur.rstrip())
            cur = u
        else:
            cur += u
    if cur.strip():
        out.append(cur.rstrip())
    return out


# ----------------------------------------------------------------------------
# SOI layout
# ----------------------------------------------------------------------------
def columns(hier, mixed):
    c = [("no", "No.", "序号", 17, "r"), ("en", "Investee name", "被投资企业英文名称", 134, "l"),
         ("zh", "Investee name (Chinese)", "被投资企业中文名称", 98, "l")]
    if hier == "listing_status":
        c.append(("ind", "Industry", "所属行业", 74, "l"))
    else:
        c.append(("city", "City / Province", "城市／省份", 70, "l"))
    c += [("instr", "Instrument", "投资工具", 58, "l"), ("date", "First invested", "首次投资日", 44, "l"),
          ("pct_eq", "% equity", "持股比例", 30, "r"), ("cost", "Cost", "投资成本", 54, "r"),
          ("fv", "Fair value", "公允价值", 54, "r"), ("unreal", "Unrealised gain/(loss)", "未实现损益", 52, "r"),
          ("pct_na", "% of net assets", "占净资产比", 36, "r"), ("val", "Valuation / FV level", "估值方法／层级", 72, "l")]
    if mixed:
        c.append(("ccy", "Ccy", "币种", 20, "l"))
    return c


def geometry(cols):
    gap = 3.0
    total = sum(w for *_, w, _a in cols) + gap * (len(cols) - 1)
    extra = PAGE[0] - 2 * MX - total
    assert extra >= 0, f"columns too wide by {-extra}"
    xs, x = {}, MX
    for k, (key, _e, _z, w, al) in enumerate(cols):
        w2 = w + (extra if key == "en" else 0)
        xs[key] = (x, x + w2, al)
        x += w2 + gap
    return xs


@dataclass
class Ln:
    kind: str                # head sub total item note
    label: str = ""
    label_zh: str = ""
    h: H | None = None
    vals: dict = field(default_factory=dict)
    cont: bool = False


def group_vals(rows, NA):
    c, f = sum(h.cost for h in rows), sum(h.fv for h in rows)
    return {"cost": c, "fv": f, "unreal": f - c, "pct_na": f / NA}


def build_lines(hs, S, hier, mixed, fx, fm, info):
    NA = S["na"]
    L, groups = [], []
    if hier == "industry":
        keyf = lambda h: (h.industry, h.industry_zh)
    else:
        keyf = lambda h: STATUS[h.status]
    seen = []
    for h in hs:
        if keyf(h) not in seen:
            seen.append(keyf(h))
    for key in seen:
        rows = [h for h in hs if keyf(h) == key]
        L.append(Ln("head", key[0], key[1]))
        L += [Ln("item", h=h) for h in rows]
        v = group_vals(rows, NA)
        L.append(Ln("sub", f"Subtotal: {key[0]}", f"小计：{key[1]}", vals=v))
        groups.append({"group": key[0], "group_zh": key[1], "rows": len(rows), "cost": v["cost"], "fair_value": v["fv"],
                       "unrealized": v["unreal"], "pct_of_net_assets": round(v["fv"] / NA, 6)})
    L.append(Ln("total", "Total investments", "投资合计", vals=group_vals(hs, NA)))
    L.append(Ln("note", f"Amounts in {fm.en} ({fm.zh}); % of net assets is of total net assets attributable to the partners."))
    L.append(Ln("note", "Fair value levels per ASC 820 / CAS 39: L1 quoted, L2 observable inputs (including quoted shares under lock-up and NAV), L3 unobservable. DLOM = discount for lack of marketability; OPM = option pricing model."))
    if mixed:
        L.append(Ln("note", f"Ccy = currency of denomination. USD-denominated holdings are translated into RMB at USD/RMB {info['rate']:.4f} (period-end rate); amounts shown are in RMB. 美元计价投资按期末汇率 {info['rate']:.4f} 折算为人民币列示。"))
    return L, groups


def lh(L):
    return {"head": 10.0, "sub": 10.0, "total": 12.0, "item": ROW_H}.get(L.kind, 0)


def note_lines(L, avail_w):
    return wrap(L.label, 5.6, avail_w)


def paginate(lines, top_h):
    avail_w = PAGE[0] - 2 * MX
    pages, cur, used = [], [], 0.0
    cur_head = None
    i = 0
    for L in lines:
        if L.kind == "note":
            L.vals = {"wrapped": note_lines(L, avail_w)}
    while i < len(lines):
        L = lines[i]
        if L.kind == "note":
            need = len(L.vals["wrapped"]) * 7.0 + 1
        elif L.kind == "head":
            need = lh(L) + ROW_H * 2
        else:
            need = lh(L)
        if used + need > top_h and cur:
            pages.append(cur)
            cur, used = [], 0.0
            if L.kind in ("item", "sub") and cur_head is not None:
                c = Ln("head", cur_head.label + " (continued)", cur_head.label_zh + "（续）", cont=True)
                cur.append(c)
                used += lh(c)
        if L.kind == "head":
            cur_head = L
        cur.append(L)
        used += (len(L.vals["wrapped"]) * 7.0 + 1) if L.kind == "note" else lh(L)
        i += 1
    if cur:
        pages.append(cur)
    return pages


# ----------------------------------------------------------------------------
# Rendering
# ----------------------------------------------------------------------------
class R:
    def __init__(self, target, hs, S, fx, fm, info, spec, groups, total=None):
        self.hs, self.S, self.fx, self.fm, self.info, self.spec, self.groups = hs, S, fx, fm, info, spec, groups
        self.c = canvas.Canvas(target, pagesize=PAGE, invariant=1)
        self.c.setTitle(info["name"] + " - synthetic holdings schedule")
        self.c.setAuthor("autodoc_etl synthetic corpus")
        self.n, self.N = 0, total or 0
        self.mixed = "multicurrency" in spec.flags

    def begin(self, title_en, title_zh, units=True):
        c, f, info = self.c, self.fm, self.info
        if self.n:
            c.showPage()
        self.n += 1
        c.setPageSize(PAGE)
        H_ = PAGE[1]
        draw(c, MX, H_ - 26, info["name"], 8.5, "Helvetica-Bold")
        draw(c, MX, H_ - 36, info["name_zh"], 7.5)
        draw(c, PAGE[0] - MX, H_ - 26, f"{title_en}  {title_zh}", 8.5, "Helvetica-Bold", "r")
        pe = info["pe"]
        draw(c, PAGE[0] - MX, H_ - 36, f"As of {pe.day} {pe:%B %Y}  截至{pe.year}年{pe.month}月{pe.day}日"
             + (f"   Amounts in {f.en}  {f.zh}" if units else ""), 6.8, "Helvetica", "r")
        c.setFillGray(0.5)
        c.setFont("Helvetica", 6.0)
        c.drawString(MX, 16, FOOTER)
        c.setFillGray(0.3)
        draw(c, PAGE[0] - MX, 16, f"Page {self.n} of {self.N or '?'}  第{self.n}页，共{self.N or '?'}页", 6.0, "Helvetica", "r")
        c.setFillGray(0)

    def cover(self):
        c, S, f, info = self.c, self.S, self.fm, self.info
        self.begin("Statement of Net Assets", "净资产状况表")
        y = PAGE[1] - 70
        paras = [
            f"Basis of preparation. The Fund is an evergreen RMB fund established as a limited partnership in the People's Republic of China, "
            f"managed by {info['gp']}. These statements present the Fund's investments at fair value and are prepared under PRC Accounting Standards for Business Enterprises. "
            f"The reporting currency is the Renminbi (RMB). Amounts are shown in {f.en}.",
            f"编制基础。本基金为在中华人民共和国设立的长青型人民币有限合伙基金，由{info['gp_zh']}管理。本报表按公允价值列示基金投资，依照中国企业会计准则编制，"
            f"列报货币为人民币，金额单位为{f.zh}。",
        ]
        if self.mixed:
            fxr = self.fx["USD"]
            paras += [f"Foreign currency. Investments denominated in US dollars are translated into RMB at the period-end rate of USD/RMB {fxr['rate']:.4f}. "
                      f"USD-denominated investments total USD {fxr['local'] / 1000:,.0f} thousand, equal to RMB {fxr['rmb'] / 1000:,.0f} thousand.",
                      f"外币折算。以美元计价的投资按期末汇率 {fxr['rate']:.4f} 折算为人民币。"]
        for p in paras:
            for ln in wrap(p, 7.5, PAGE[0] - 2 * MX):
                draw(c, MX, y, ln, 7.5)
                y -= 10.5
            y -= 4
        y -= 6
        rows = [("Investments, at fair value", "按公允价值计量的投资", S["total_fv"], 0), ("Cash and bank balances", "货币资金", S["cash"], 0),
                ("Other receivables", "其他应收款", S["recv"], 0), ("Total assets", "资产合计", S["assets"], 1),
                ("Management fee payable", "应付管理费", S["mfp"], 0), ("Other payables", "其他应付款", S["oth"], 0),
                ("Total liabilities", "负债合计", S["liab"], 1),
                ("Net assets attributable to partners", "归属于合伙人的净资产", S["na"], 1)]
        xr = PAGE[0] - MX - 60
        draw(c, xr, y, f"{f.en}  {f.zh}", 6.8, "Helvetica-Bold", "r")
        y -= 12
        for en, zh, v, b in rows:
            draw(c, MX, y, f"{en}  {zh}", 7.2, "Helvetica-Bold" if b else "Helvetica")
            t = f.txt(v)
            draw(c, xr, y, t, 7.2, "Helvetica-Bold" if b else "Helvetica", "r")
            y -= 11
        y -= 6
        draw(c, MX, y, f"Auditor: {info['auditor']}  {info['auditor_zh']}", 7.2)
        draw(c, MX, y - 11, f"General partner: {info['gp']}  {info['gp_zh']}", 7.2)

    def soi(self, pages, cols, xs):
        c, f, NA = self.c, self.fm, self.S["na"]
        zebra, hair = "zebra" in self.spec.flags, "hairline" in self.spec.flags
        for pi, items in enumerate(pages):
            self.begin("Schedule of Investments" + (" (continued)" if pi else ""), "投资明细表" + ("（续）" if pi else ""))
            y = PAGE[1] - 46
            for key, en, zh, w, al in cols:
                x0, x1, _ = xs[key]
                for k, t in enumerate((en, zh)):
                    wl = wrap(t, 5.4, x1 - x0 + 2, "Helvetica-Bold") or [t]
                    lines_ = wl if k == 0 else wl[:1]
                    for j, ln in enumerate(lines_):
                        yy = y - 6 - (0 if k == 0 else 6.2 * len(wrap(en, 5.4, x1 - x0 + 2, "Helvetica-Bold"))) - j * 6.2
                        draw(c, x1 if al == "r" else x0, yy, ln, 5.4, "Helvetica-Bold", "r" if al == "r" else "l")
            y -= 24
            c.setLineWidth(0.4)
            c.line(MX, y, PAGE[0] - MX, y)
            y -= 1
            z = 0
            for L in items:
                if L.kind == "note":
                    for ln in L.vals["wrapped"]:
                        draw(c, MX, y - 6, ln, 5.6, "Helvetica-Oblique")
                        y -= 7.0
                    y -= 1
                    continue
                h = lh(L)
                base = y - h + 2.3
                if L.kind == "item":
                    hh = L.h
                    z ^= 1
                    if zebra and z:
                        c.setFillGray(0.92)
                        c.rect(MX - 1, y - h, PAGE[0] - 2 * MX + 2, h, stroke=0, fill=1)
                        c.setFillGray(0)
                    cells = {"no": str(hh.no), "en": hh.en, "zh": hh.zh, "ind": hh.industry, "city": hh.city, "instr": hh.instr,
                             "date": hh.date.strftime("%Y/%m/%d"), "pct_eq": f"{hh.pct_eq * 100:.2f}",
                             "cost": f.txt(hh.cost), "fv": f.txt(hh.fv), "unreal": f.txt(hh.unreal),
                             "pct_na": pct2(hh.fv / NA), "val": f"{hh.method} / {hh.level}", "ccy": hh.ccy if hh.ccy == "USD" else "RMB"}
                    for key, *_ in cols:
                        x0, x1, al = xs[key]
                        t = cells[key]
                        if al == "r":
                            pw = stringWidth(")", "Helvetica", BODY)
                            draw(c, x1 if (t.endswith(")") or key in ("no", "pct_eq")) else x1 - pw, base, t, BODY, "Helvetica", "r")
                        else:
                            assert tw(t, BODY) <= x1 - x0 + 0.5, f"{key} text too wide: {t!r}"
                            draw(c, x0, base, t, BODY)
                    if hair:
                        c.setStrokeGray(0.75); c.setLineWidth(0.2); c.line(MX, y - h, PAGE[0] - MX, y - h); c.setStrokeGray(0)
                else:
                    bold = "Helvetica-Bold"
                    if L.kind == "sub" or L.kind == "total":
                        c.setLineWidth(0.4)
                        for key in ("cost", "fv", "unreal", "pct_na"):
                            x0, x1, _ = xs[key]
                            c.line(x0, y - 0.5, x1, y - 0.5)
                    draw(c, xs["en"][0], base, L.label + ("  " + L.label_zh if L.label_zh else ""), BODY + 0.4, bold)
                    if L.kind in ("sub", "total"):
                        v = L.vals
                        for key, t in (("cost", f.txt(v["cost"])), ("fv", f.txt(v["fv"])), ("unreal", f.txt(v["unreal"])), ("pct_na", pct2(v["pct_na"]))):
                            x1 = xs[key][1]
                            pw = stringWidth(")", bold, BODY)
                            draw(c, x1 if t.endswith(")") else x1 - pw, base, t, BODY, bold, "r")
                    if L.kind == "total":
                        c.setLineWidth(0.4); c.line(MX, y - h + 0.5, PAGE[0] - MX, y - h + 0.5)
                y -= h

    def notes(self):
        c, f, S = self.c, self.fm, self.S
        self.begin("Notes: Fair Value Hierarchy", "附注：公允价值层级")
        y = PAGE[1] - 70
        draw(c, MX, y, "Investments by fair value level  按公允价值层级列示的投资", 7.5, "Helvetica-Bold")
        y -= 14
        xr = [380, 450, 520, 590]
        for x, t in zip(xr, ["Level 1 第一层", "Level 2 第二层", "Level 3 第三层", "Total 合计"]):
            draw(c, x, y, t, 6.8, "Helvetica-Bold", "r")
        y -= 11
        tot = [0, 0, 0]
        for key in self.groups_for_levels():
            row = self.levels[key]
            vals = [row["L1"], row["L2"], row["L3"]]
            tot = [a + b for a, b in zip(tot, vals)]
            draw(c, MX, y, key, 6.8)
            for x, v in zip(xr, vals + [sum(vals)]):
                draw(c, x, y, f.txt(v), 6.8, "Helvetica", "r")
            y -= 10
        draw(c, MX, y, "Total investments  投资合计", 6.8, "Helvetica-Bold")
        for x, v in zip(xr, tot + [sum(tot)]):
            draw(c, x, y, f.txt(v), 6.8, "Helvetica-Bold", "r")
        assert sum(tot) == S["total_fv"]
        if self.fx:
            y -= 24
            fxr = self.fx["USD"]
            draw(c, MX, y, "Foreign currency investments  外币投资", 7.5, "Helvetica-Bold")
            draw(c, MX, y - 12, f"USD {fxr['local'] / 1000:,.0f} thousand at USD/RMB {fxr['rate']:.4f} = RMB {fxr['rmb'] / 1000:,.0f} thousand", 6.8)

    def groups_for_levels(self):
        self.levels = {}
        for h in self.hs:
            row = self.levels.setdefault(STATUS[h.status][0], {"L1": 0, "L2": 0, "L3": 0})
            row[h.level] += h.fv
        return [STATUS[s][0] for s in STATUS_ORDER if STATUS[s][0] in self.levels]


def render(path_or_buf, hs, S, fx, fm, info, spec, groups, pages, cols, xs, total=None):
    r = R(path_or_buf, hs, S, fx, fm, info, spec, groups, total)
    r.cover()
    r.soi(pages, cols, xs)
    r.notes()
    r.c.showPage()
    r.c.save()
    return r


# ----------------------------------------------------------------------------
# Document + ground truth
# ----------------------------------------------------------------------------
N_ROWS = {"short": 100, "long": 310}


def money(v, raw):
    return {"value": v, "raw": raw}


def make_doc(spec: CnSpec, pdf_path: Path):
    d = spec.dims
    hier, mixed = d["hierarchy"], "multicurrency" in spec.flags
    hs, S, fx, fm, info = build(spec, N_ROWS[d["length"]])
    cols = columns(hier, mixed)
    xs = geometry(cols)
    lines, groups = build_lines(hs, S, hier, mixed, fx, fm, info)
    top_h = PAGE[1] - 46 - 25 - 30
    pages = paginate(lines, top_h)
    assert (len(pages) >= 6) if d["length"] == "long" else (2 <= len(pages) <= 3), (spec.doc_id, len(pages))
    for pi, items in enumerate(pages):
        for L in items:
            if L.h is not None:
                L.h.page = SOI_START + pi
    buf = io.BytesIO()
    r = render(buf, hs, S, fx, fm, info, spec, groups, pages, cols, xs)
    total = r.n
    render(str(pdf_path), hs, S, fx, fm, info, spec, groups, pages, cols, xs, total)
    max_rows = max(sum(1 for L in p if L.kind == "item") for p in pages)

    holdings = []
    for h in hs:
        row = {"company_name": h.en, "company_name_zh": h.zh, "instrument_type": h.instr, "sector": h.industry}
        if hier == "industry":
            row["geography"] = h.city
        if mixed:
            row["currency"] = "USD" if h.ccy == "USD" else "CNY"
        row["total_cost"] = money(h.cost, fm.txt(h.cost))
        row["fair_value"] = money(h.fv, fm.txt(h.fv))
        row["unrealized_gain_loss"] = money(h.unreal, fm.txt(h.unreal))
        row["source"] = {"page": h.page}
        holdings.append(row)
    soi_pages = list(range(SOI_START, SOI_START + len(pages)))
    gt_h = {"holdings": holdings, "totals": {
        "soiPages": soi_pages,
        "totalCost": money(S["total_cost"], fm.txt(S["total_cost"])),
        "totalFairValue": money(S["total_fv"], fm.txt(S["total_fv"])),
        "totalPartnersCapital": money(S["na"], fm.txt(S["na"]))}}
    fund_attrs = {"fund_name": info["name"], "general_partner": info["gp"], "audit_firm": info["auditor"],
                  "accounting_method": "PRC CAS", "fund_type": "Private Equity", "period_end": info["pe"].isoformat(),
                  "total_partners_capital": S["na"], "total_investments_fair_value": S["total_fv"],
                  "geography": "China", "fund_status": "active", "valuation_logic": "FairValue"}
    visible = ["company_name", "instrument_type", "total_cost", "fair_value", "sector"] + (["geography"] if hier == "industry" else [])
    levels = r.levels
    meta = {
        "doc_id": spec.doc_id, "pdf": f"{spec.doc_id}.pdf", "generator": "autodoc_etl/evals/synth/generate.py (dense_cn.py)",
        "seed": spec.seed,
        "dimensions": {**d, "currency": "mixed" if mixed else "single", "scanned": "scan" in spec.flags,
                       "orientation_soi": "landscape", "flags": sorted(spec.flags)},
        "edge_case": "",
        "units": fm.mult, "units_label": fm.en, "units_label_zh": fm.zh, "currency": "CNY",
        "text_layer": "scan" not in spec.flags, "page_count": total, "soi_page_count": len(pages),
        "expected_row_count": len(holdings), "visible_fields": visible,
        "page_numbering": "1-based physical page index",
        "soi_columns": len(cols), "soi_body_font_pt": BODY, "soi_rows_per_page_max": max_rows,
        "scan_dpi": SCAN_DPI if "scan" in spec.flags else None,
        "statements": {"total_cost": S["total_cost"], "total_fv": S["total_fv"], "cash": S["cash"], "assets": S["assets"],
                       "liab": S["liab"], "net_assets": S["na"]},
        "soi_group_subtotals": groups,
        "fx": fx,
        "fair_value_levels": levels,
        "note_holding_levels": [h.level for h in hs],
    }
    return {"holdings": gt_h, "fund_attrs": fund_attrs, "meta": meta}, total, len(pages), len(holdings)


SCAN_DPI = 175
