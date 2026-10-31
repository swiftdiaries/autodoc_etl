# /// script
# requires-python = ">=3.11"
# dependencies = ["pymupdf>=1.24"]
# ///
"""Check the corpus: every GT raw cell is printed on its page, raw parses to the GT value under the doc's units,
totals appear, scanned PDFs have no text layer, and no real audit-firm names appear.

    uv run verify.py --corpus corpus/ --gt gt/
"""
import argparse, json, re, sys
from collections import Counter
from decimal import Decimal
from pathlib import Path
import pymupdf

def count_token(raw, toks, text):
    """Occurrences of a cell token on a page. Word tokens first; the regex over page text also finds a cell that
    extraction fused with adjacent CJK or other text (no whitespace between them)."""
    rx = r"(?<![\d,.])" + re.escape(raw) + r"(?![\d,])"
    return max(toks[raw], len(re.findall(rx, text)))


def squash(s):
    return re.sub(r"\s+", "", s)


BANNED = ["kpmg", "deloitte", "pricewaterhouse", "pwc", "ernst", "grant thornton", "bdo ", "mazars", "rsm "]
# Names visible in the public reference pages the realistic families were modelled on (layout only). Whole words, so
# "ares" does not hit "shares".
BANNED_WORDS = re.compile(r"\b(" + "|".join([
    "abry", "advent international", "ares", "bain capital", "blackstone", "blackrock", "apollo", "threadneedle",
    "columbia threadneedle", "pengana", "mainepers", "new mexico erb", "erb", "angelo gordon", "arclight", "audax",
    "barings", "berkshire fund", "affinity asia", "alinda", "amerra", "acm permanent", "inflexion", "apposite",
    "stirling square", "verdane", "procuritas", "dbag", "chequers", "capvis", "corpfin", "bridgepoint",
    "clayton, dubilier", "comvest", "industry ventures", "hicks, muse", "fletcher spaght", "eig energy",
    "ct private equity", "f&c", "goode partners", "edison venture", "five point energy", "vaaka", "montefiore",
]) + r")\b", re.I)


NOT_MEANINGFUL = {"NM", "N/A", "n/a", "NA"}


def parse(raw, mult):
    """Printed cell -> GT value. "-" is zero; NM/N/A is None. "£4.6m" (prose) carries its own millions."""
    s = raw.strip()
    if s in ("—", "-"):
        return 0
    if s in NOT_MEANINGFUL:
        return None
    if re.fullmatch(r"[£€$]?\(?-?[\d,.]+\)?m", s):
        mult = 1_000_000
    neg = s.startswith("(") and s.endswith(")") or s.startswith("-")
    v = Decimal(re.sub(r"[^0-9.]", "", s)) * mult
    return int(-v if neg else v)


def parse_rate(raw):
    s = raw.strip()
    if s in NOT_MEANINGFUL:
        return None
    return float(re.sub(r"[^0-9.\-]", "", s))


def page_cells(problems, need, toks, texts):
    for pg, c in need.items():
        for raw, n in c.items():
            have = count_token(raw, toks[pg], texts[pg])
            if have < n:
                problems.append(f"p{pg}: {raw!r} needed {n}, found {have}")


MONEY_FIELDS = ("commitment", "contributed", "distributions", "nav", "total_value")


def check_fund_positions(gt, m, toks, texts, problems):
    fp = gt["fund_positions"]
    rows, t = fp["positions"], fp["totals"]
    need = {}
    for r in rows:
        pg = r["source"]["page"]
        if pg not in t["schedulePages"]:
            problems.append(f"{r['fund_name']}: page {pg} outside schedulePages")
        for k in MONEY_FIELDS:
            if k in r:
                if parse(r[k]["raw"], m["units"]) != r[k]["value"]:
                    problems.append(f"{r['fund_name']} {k}: raw {r[k]['raw']!r} != {r[k]['value']}")
                need.setdefault(pg, Counter())[r[k]["raw"]] += r[k]["raw"] != "-"
        for k in ("net_irr", "moic"):
            if k in r:
                if parse_rate(r[k]["raw"]) != r[k]["value"]:
                    problems.append(f"{r['fund_name']} {k}: raw {r[k]['raw']!r} != {r[k]['value']}")
                need.setdefault(pg, Counter())[r[k]["raw"]] += 1
        if "total_value" in r and r["total_value"]["value"] != r["nav"]["value"] + r["distributions"]["value"]:
            problems.append(f"{r['fund_name']}: total_value != nav + distributions")
        if toks is not None and squash(r["fund_name"]) not in squash(texts[pg]):
            problems.append(f"p{pg}: fund name {r['fund_name']!r} not on page")
    for k in MONEY_FIELDS:
        if k in t and sum(r[k]["value"] for r in rows) != t[k]["value"]:
            problems.append(f"rows do not sum to total {k}")
    if toks is not None:
        page_cells(problems, {pg: Counter({raw: n for raw, n in c.items() if n}) for pg, c in need.items()}, toks, texts)
        last = t["schedulePages"][-1]
        for k in MONEY_FIELDS:
            if k in t and count_token(t[k]["raw"], toks[last], texts[last]) < 1:
                problems.append(f"total {k} {t[k]['raw']!r} not on last schedule page")
    if len(rows) != m["expected_row_count"]:
        problems.append("row count mismatch")


def check_multi_fund(gt, m, problems):
    """Feeder line ties to the feeder's statement; look-through rows sum to the master's schedule total."""
    mf = m["dimensions"].get("multi_fund", "single")
    if mf == "single" or "funds_in_document" not in m:
        return
    funds = {f["role"]: f for f in m["funds_in_document"]}
    t = gt["holdings"]["totals"]
    task = m["task"]
    if mf == "feeder_line":
        if len(gt["holdings"]["holdings"]) != 1 or task.get("fund") != funds["feeder"]["name"]:
            problems.append("feeder_line GT must be the feeder's single line")
        if t["totalFairValue"]["value"] != funds["feeder"]["total_fair_value"]:
            problems.append("feeder line does not tie to the feeder's statement")
        if gt["holdings"]["holdings"][0]["company_name"] != funds["master"]["name"]:
            problems.append("feeder line does not name the master fund")
    elif mf == "look_through":
        if not task.get("look_through") or task.get("fund") != funds["feeder"]["name"]:
            problems.append("look_through task must name the feeder with look_through")
        if t["totalFairValue"]["value"] != funds["master"]["total_fair_value"] or t["soiPages"] != funds["master"]["soi_pages"]:
            problems.append("look-through GT does not tie to the master's schedule")
    elif mf == "umbrella":
        named = [f for f in m["funds_in_document"] if f["name"] == task.get("fund")]
        if len(named) != 1 or named[0]["total_fair_value"] != t["totalFairValue"]["value"]:
            problems.append("umbrella GT does not tie to the named series")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--corpus", default="corpus")
    ap.add_argument("--gt", default="gt")
    a = ap.parse_args()
    bad = 0
    for f in sorted(Path(a.gt).glob("*.json")):
        gt = json.loads(f.read_text())
        m = gt["meta"]
        doc = pymupdf.open(Path(a.corpus) / m["pdf"])
        problems = []
        toks = texts = None
        if len(doc) != m["page_count"]:
            problems.append(f"page_count {len(doc)} != {m['page_count']}")
        if not m["text_layer"]:
            n = sum(len(p.get_text().strip()) for p in doc)
            imgs = all(p.get_images() for p in doc)
            if n or not imgs:
                problems.append(f"scanned doc has text={n} or missing images")
        else:
            toks, texts = {}, {}
            for i, p in enumerate(doc, 1):
                toks[i] = Counter(w[4] for w in p.get_text("words"))
                texts[i] = p.get_text()
                low = texts[i].lower()
                problems += [f"banned name {b} p{i}" for b in BANNED if b in low]
                problems += [f"banned name {b!r} p{i}" for b in sorted(set(BANNED_WORDS.findall(texts[i])))]
                if "SYNTHETIC TEST DOCUMENT" not in texts[i]:
                    problems.append(f"footer missing p{i}")
        if "fund_positions" in gt:
            check_fund_positions(gt, m, toks, texts, problems)
        else:
            check_holdings(gt, m, toks, texts, problems)
            check_multi_fund(gt, m, problems)
        n_rows = len(gt["fund_positions"]["positions"]) if "fund_positions" in gt else len(gt["holdings"]["holdings"])
        print(("FAIL " if problems else "ok   ") + f.stem, f"pages={len(doc)} rows={n_rows} text={m['text_layer']}", problems[:5])
        bad += bool(problems)
    sys.exit(1 if bad else 0)


def check_holdings(gt, m, toks, texts, problems):
    rows_ = gt["holdings"]["holdings"]
    tt = gt["holdings"]["totals"]
    cn = m["dimensions"]["style"] == "dense_cn"
    if toks is not None:
        need = {}
        for h in rows_:
            pg = h["source"]["page"]
            if cn:
                flat = squash(texts[pg])
                for nk in ("company_name", "company_name_zh"):
                    if squash(h[nk]) not in flat:
                        problems.append(f"p{pg}: {nk} {h[nk]!r} not on page")
            elif m["dimensions"].get("family") and squash(h["company_name"]) not in squash(texts[pg]):
                problems.append(f"p{pg}: name {h['company_name']!r} not on page")
            for k in ("total_cost", "fair_value", "unrealized_gain_loss", "realized_gain_loss"):
                if k not in h:
                    continue
                raw = h[k]["raw"]
                if parse(raw, m["units"]) != h[k]["value"]:
                    problems.append(f"raw {raw!r} != {h[k]['value']}")
                if k == "realized_gain_loss" and raw.endswith("m"):
                    if not any(raw in t for t in texts.values()):
                        problems.append(f"prose gain {raw!r} not in document")
                    continue
                need.setdefault(pg, Counter())[raw] += 1
        page_cells(problems, need, toks, texts)
        lp = tt["soiPages"][-1]
        for k in ("totalCost", "totalFairValue"):
            if k in tt and count_token(tt[k]["raw"], toks[lp], texts[lp]) < 1:
                problems.append(f"total {k} {tt[k]['raw']!r} not on last SOI page")
        if cn and count_token(tt["totalPartnersCapital"]["raw"], toks[1], texts[1]) < 1:
            problems.append("net assets total not on page 1")
        pc = tt["totalPartnersCapital"]["raw"]
        if not any(count_token(pc, toks[i], texts[i]) for i in toks):
            problems.append(f"partners' capital {pc!r} not printed")
    if sum(h["fair_value"]["value"] for h in rows_) != tt["totalFairValue"]["value"]:
        problems.append("rows do not sum to total FV")
    if all("total_cost" in h for h in rows_) and sum(h["total_cost"]["value"] for h in rows_) != tt["totalCost"]["value"]:
        problems.append("rows do not sum to total cost")
    for h in rows_:
        if "unrealized_gain_loss" in h and h["unrealized_gain_loss"]["value"] != h["fair_value"]["value"] - h["total_cost"]["value"]:
            problems.append(f"unrealised != fv - cost for {h['company_name']}")
    if "soi_group_subtotals" in m:
        gs = m["soi_group_subtotals"]
        if all("total_cost" in h for h in rows_) and sum(x["cost"] for x in gs) != tt["totalCost"]["value"]:
            problems.append("group subtotals do not sum to grand total cost")
        if sum(x["fair_value"] for x in gs) != tt["totalFairValue"]["value"]:
            problems.append("group subtotals do not sum to grand total")
        if sum(x["rows"] for x in gs) != len(rows_):
            problems.append("group subtotal row counts mismatch")
        if "net_assets" in m["statements"] and m["statements"]["net_assets"] != tt["totalPartnersCapital"]["value"]:
            problems.append("net assets mismatch")
    if len(rows_) != m["expected_row_count"]:
        problems.append("row count mismatch")


if __name__ == "__main__":
    main()
