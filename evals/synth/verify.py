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


def parse(raw, mult):
    s = raw.strip()
    if s in ("—", "-"):
        return 0
    neg = s.startswith("(") and s.endswith(")")
    v = Decimal(re.sub(r"[^0-9.]", "", s)) * mult
    return int(-v if neg else v)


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
        if len(doc) != m["page_count"]:
            problems.append(f"page_count {len(doc)} != {m['page_count']}")
        if not m["text_layer"]:
            n = sum(len(p.get_text().strip()) for p in doc)
            imgs = all(p.get_images() for p in doc)
            if n or not imgs:
                problems.append(f"scanned doc has text={n} or missing images")
            nrows = 0
        else:
            toks, texts = {}, {}
            for i, p in enumerate(doc, 1):
                toks[i] = Counter(w[4] for w in p.get_text("words"))
                texts[i] = p.get_text()
                low = p.get_text().lower()
                problems += [f"banned name {b} p{i}" for b in BANNED if b in low]
                if "SYNTHETIC TEST DOCUMENT" not in p.get_text():
                    problems.append(f"footer missing p{i}")
            need = {}
            for h in gt["holdings"]["holdings"]:
                cn = m["dimensions"]["style"] == "dense_cn"
                if cn:
                    flat = squash(texts[h["source"]["page"]])
                    for nk in ("company_name", "company_name_zh"):
                        if squash(h[nk]) not in flat:
                            problems.append(f"p{h['source']['page']}: {nk} {h[nk]!r} not on page")
                for k in ("total_cost", "fair_value", "unrealized_gain_loss"):
                    if k not in h:
                        continue
                    raw = h[k]["raw"]
                    if parse(raw, m["units"]) != h[k]["value"]:
                        problems.append(f"raw {raw!r} != {h[k]['value']}")
                    need.setdefault(h["source"]["page"], Counter())[raw] += 1
            for pg, c in need.items():
                for raw, n in c.items():
                    have = count_token(raw, toks[pg], texts[pg])
                    if have < n:
                        problems.append(f"p{pg}: {raw!r} needed {n}, found {have}")
            t = gt["holdings"]["totals"]
            lp = t["soiPages"][-1]
            for k in ("totalCost", "totalFairValue"):
                if count_token(t[k]["raw"], toks[lp], texts[lp]) < 1:
                    problems.append(f"total {k} {t[k]['raw']!r} not on last SOI page")
            if m["dimensions"]["style"] == "dense_cn" and count_token(t["totalPartnersCapital"]["raw"], toks[1], texts[1]) < 1:
                problems.append("net assets total not on page 1")
        s = sum(h["fair_value"]["value"] for h in gt["holdings"]["holdings"])
        if s != gt["holdings"]["totals"]["totalFairValue"]["value"]:
            problems.append("rows do not sum to total FV")
        rows_ = gt["holdings"]["holdings"]
        tt = gt["holdings"]["totals"]
        if sum(h["total_cost"]["value"] for h in rows_) != tt["totalCost"]["value"]:
            problems.append("rows do not sum to total cost")
        for h in rows_:
            if "unrealized_gain_loss" in h and h["unrealized_gain_loss"]["value"] != h["fair_value"]["value"] - h["total_cost"]["value"]:
                problems.append(f"unrealised != fv - cost for {h['company_name']}")
        if "soi_group_subtotals" in m:
            gs = m["soi_group_subtotals"]
            if (sum(x["cost"] for x in gs), sum(x["fair_value"] for x in gs)) != (tt["totalCost"]["value"], tt["totalFairValue"]["value"]):
                problems.append("group subtotals do not sum to grand total")
            if sum(x["rows"] for x in gs) != len(rows_):
                problems.append("group subtotal row counts mismatch")
            if m["statements"]["net_assets"] != tt["totalPartnersCapital"]["value"]:
                problems.append("net assets mismatch")
        if len(gt["holdings"]["holdings"]) != m["expected_row_count"]:
            problems.append("row count mismatch")
        print(("FAIL " if problems else "ok   ") + f.stem, f"pages={len(doc)} rows={m['expected_row_count']} text={m['text_layer']}", problems[:5])
        bad += bool(problems)
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
