#!/usr/bin/env python3
"""Score autodoc_etl job outputs against the synthetic corpus ground truth.

    python3 score.py --gt gt/ --pred predictions/ [--out report.json]

predictions/<doc_id>.holdings.json   the `result` committed by emit_result for target "holdings"
                                     ({holdings: Holding[], totals: Totals}, see src/domain.ts)
predictions/<doc_id>.fund_attrs.json optional, flat dict like gt["fund_attrs"]
predictions/<doc_id>.run.json        optional {usd_cost, latency_ms, turns, scripts}

A doc with no holdings prediction scores zero on every row metric. Stdlib only.
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

DIM_KEYS = ["style", "hierarchy", "numfmt", "length", "fund_type", "extras", "currency", "scanned", "edge"]
MARK = re.compile(r"\((?:\d{1,2}|[a-z])\)|\[[A-Z]{3}\]|[¹²³]")


def norm_text(s) -> str:
    s = MARK.sub(" ", str(s or "").lower())
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", s)).strip()


def num(m):
    """Money -> number. Accepts {value, raw}, a bare number, or a printed string such as '(1,234)'."""
    if isinstance(m, dict):
        m = m.get("value")
    if m is None:
        return None
    if isinstance(m, (int, float)):
        return m
    s = str(m).strip().replace("—", "-").replace("–", "-")
    neg = s.startswith("(") and s.endswith(")") or s.startswith("-") and len(s) > 1
    s = re.sub(r"[^0-9.]", "", s)
    if not s:
        return 0 if str(m).strip() in ("-", "—") else None
    v = float(s)
    return -v if neg else v


def raw_of(m):
    return norm_raw(m.get("raw")) if isinstance(m, dict) else ""


def norm_raw(s):
    return re.sub(r"[\s$]", "", str(s or "")).replace("–", "—")


def norm_zh(s) -> str:
    return re.sub(r"[\s()（）]", "", str(s or ""))


def fv(h):
    return num(h.get("fair_value"))


def match_rows(gt_rows, pr_rows):
    """Exact (name, instrument, fair_value) multiset match, then greedy (name, instrument) pairing for the rest."""
    key = lambda h: (norm_text(h.get("company_name")), norm_text(h.get("instrument_type")), fv(h))
    pool = defaultdict(list)
    for j, p in enumerate(pr_rows):
        pool[key(p)].append(j)
    pairs, used, gt_rest = [], set(), []
    for i, g in enumerate(gt_rows):
        c = pool.get(key(g))
        if c:
            j = c.pop()
            pairs.append((i, j, True))
            used.add(j)
        else:
            gt_rest.append(i)
    loose = defaultdict(list)
    for j, p in enumerate(pr_rows):
        if j not in used:
            loose[key(p)[:2]].append(j)
    for i in gt_rest:
        c = loose.get(key(gt_rows[i])[:2])
        if c:
            gv = fv(gt_rows[i]) or 0
            j = min(c, key=lambda j: abs((fv(pr_rows[j]) or 0) - gv))
            c.remove(j)
            pairs.append((i, j, False))
            used.add(j)
    exact = sum(1 for p in pairs if p[2])
    return pairs, exact


def ratio(a, b):
    return a / b if b else 0.0


def score_holdings(gt, meta, pred):
    g, p = gt["holdings"], pred.get("holdings", []) or []
    pairs, exact = match_rows(g, p)
    vis = [f for f in ("sector", "geography") if f in meta["visible_fields"]]
    fields_ok = fields_n = prov_ok = num_ok = num_n = raw_ok = scale_err = 0
    for i, j, _ in pairs:
        gh, ph = g[i], p[j]
        for f in vis:
            fields_n += 1
            fields_ok += norm_text(gh.get(f)) == norm_text(ph.get(f))
        for f in ("company_name", "instrument_type"):
            fields_n += 1
            fields_ok += norm_text(gh.get(f)) == norm_text(ph.get(f))
        prov_ok += (ph.get("source") or {}).get("page") == gh["source"]["page"]
        for f in ("total_cost", "fair_value"):
            gv, pv = num(gh[f]), num(ph.get(f))
            num_n += 1
            num_ok += pv is not None and pv == gv
            raw_ok += raw_of(ph.get(f)) == raw_of(gh[f])
            if pv is not None and pv != gv and gv:
                r = abs(pv / gv) if gv else 0
                scale_err += (r in (1000, 1e6, 1e-3, 1e-6)) or pv == -gv
    zh_pairs = [(g[i], p[j]) for i, j, _ in pairs if g[i].get("company_name_zh")]
    zh_acc = ratio(sum(norm_zh(a["company_name_zh"]) == norm_zh(b.get("company_name_zh")) for a, b in zh_pairs), len(zh_pairs)) if zh_pairs else None
    ccy_pairs = [(g[i], p[j]) for i, j, _ in pairs if g[i].get("currency")]
    ccy_acc = ratio(sum(str(a["currency"]).upper() == str(b.get("currency") or "").upper() for a, b in ccy_pairs), len(ccy_pairs)) if ccy_pairs else None
    n_g, n_p = len(g), len(p)
    rec, prec = ratio(exact, n_g), ratio(exact, n_p)
    expected = meta["expected_row_count"]
    comp = max(0.0, 1 - abs(ratio(n_p, expected) - 1)) if n_p else 0.0
    t_g, t_p = gt["totals"], pred.get("totals", {}) or {}
    tot = {}
    for k in ("totalCost", "totalFairValue", "totalPartnersCapital"):
        pv = num(t_p.get(k))
        tot[k] = pv is not None and pv == num(t_g[k])
    gp, pp = set(t_g["soiPages"]), set(t_p.get("soiPages", []) or [])
    tot["soiPages"] = gp == pp
    sum_fv = sum(fv(h) or 0 for h in p)
    tot["rows_sum_to_printed_total"] = num(t_p.get("totalFairValue")) is not None and sum_fv == num(t_p.get("totalFairValue"))
    tot["rows_sum_to_true_total"] = sum_fv == num(t_g["totalFairValue"])
    return {
        "precision": prec, "recall": rec, "f1": ratio(2 * prec * rec, prec + rec),
        "rows_gt": n_g, "rows_pred": n_p, "rows_exact": exact, "rows_paired": len(pairs),
        "field_accuracy": ratio(fields_ok, fields_n),
        "provenance_accuracy": ratio(prov_ok, len(pairs)),
        "numeric_exact": ratio(num_ok, num_n), "raw_exact": ratio(raw_ok, num_n), "scale_or_sign_errors": scale_err,
        "completeness": comp,
        "zh_name_accuracy": zh_acc, "currency_accuracy": ccy_acc,
        "totals": tot, "totals_ok": sum(tot.values()) / len(tot),
        "reconciled": tot["totalFairValue"] and tot["rows_sum_to_true_total"],
    }


def score_attrs(gt, pred):
    ok = 0
    for k, v in gt.items():
        pv = pred.get(k)
        if isinstance(v, (int, float)):
            ok += num(pv) == v
        else:
            ok += norm_text(pv) == norm_text(v)
    return ratio(ok, len(gt))


def load(p):
    return json.loads(Path(p).read_text()) if Path(p).exists() else None


ZERO = {"precision": 0.0, "recall": 0.0, "f1": 0.0, "field_accuracy": 0.0, "provenance_accuracy": 0.0,
        "numeric_exact": 0.0, "raw_exact": 0.0, "completeness": 0.0, "totals_ok": 0.0, "reconciled": False}
METRICS = ["precision", "recall", "f1", "field_accuracy", "provenance_accuracy", "numeric_exact", "raw_exact",
           "completeness", "totals_ok", "reconciled", "zh_name_accuracy", "currency_accuracy", "fund_attrs_accuracy", "usd_cost", "latency_ms", "turns", "scripts"]


def mean(rows, k):
    xs = [float(r[k]) for r in rows if r.get(k) is not None]
    return sum(xs) / len(xs) if xs else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--gt", default="gt")
    ap.add_argument("--pred", required=True)
    ap.add_argument("--out")
    a = ap.parse_args()
    docs = {}
    for f in sorted(Path(a.gt).glob("*.json")):
        gt = json.loads(f.read_text())
        did = f.stem
        ph = load(Path(a.pred) / f"{did}.holdings.json")
        row = dict(ZERO) if ph is None else score_holdings(gt["holdings"], gt["meta"], ph)
        if ph is None:
            has = lambda f: 0.0 if any(h.get(f) for h in gt["holdings"]["holdings"]) else None
            row["zh_name_accuracy"], row["currency_accuracy"] = has("company_name_zh"), has("currency")
        row["missing_prediction"] = ph is None
        pa = load(Path(a.pred) / f"{did}.fund_attrs.json")
        row["fund_attrs_accuracy"] = score_attrs(gt["fund_attrs"], pa) if pa is not None else None
        run = load(Path(a.pred) / f"{did}.run.json") or {}
        for k in ("usd_cost", "latency_ms", "turns", "scripts"):
            row[k] = run.get(k)
        d = gt["meta"]["dimensions"]
        row["dims"] = {k: str(d.get(k, d.get("scanned") if k == "scanned" else None)) for k in DIM_KEYS if k not in ("edge", "currency")}
        row["dims"]["currency"] = str(d.get("currency") or ("mixed" if d.get("extras") == "multicurrency" else "single"))
        row["dims"]["scanned"] = str(d["scanned"])
        row["dims"]["edge"] = str(bool(gt["meta"]["edge_case"]))
        docs[did] = row
    rows = list(docs.values())
    report = {"n_docs": len(rows), "aggregate": {k: mean(rows, k) for k in METRICS}, "by_dimension": {}, "docs": docs}
    for dim in DIM_KEYS:
        groups = defaultdict(list)
        for r in rows:
            groups[r["dims"][dim]].append(r)
        report["by_dimension"][dim] = {v: {"n": len(rs), **{k: mean(rs, k) for k in METRICS}} for v, rs in sorted(groups.items())}
    cols = ["recall", "precision", "field_accuracy", "provenance_accuracy", "numeric_exact", "completeness", "totals_ok", "reconciled", "zh_name_accuracy", "currency_accuracy", "usd_cost"]
    fmt = lambda x: "   -  " if x is None else f"{x:6.3f}"
    head = lambda t: print(f"\n{t:<34}{'n':>3} " + " ".join(f"{c[:6]:>6}" for c in cols))
    head("per doc")
    for did, r in docs.items():
        print(f"{did:<34}{'':>3} " + " ".join(fmt(float(r[c]) if r.get(c) is not None else None) for c in cols))
    head("AGGREGATE")
    print(f"{'all':<34}{len(rows):>3} " + " ".join(fmt(report['aggregate'][c]) for c in cols))
    for dim, groups in report["by_dimension"].items():
        head(f"by {dim}")
        for v, m in groups.items():
            print(f"  {v:<32}{m['n']:>3} " + " ".join(fmt(m[c]) for c in cols))
    if a.out:
        Path(a.out).write_text(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
