#!/usr/bin/env python3
"""Score autodoc_etl job outputs against the synthetic corpus ground truth.

    python3 score.py --gt gt/ --pred predictions/ [--out report.json]

predictions/<doc_id>.<target>.json   the `result` committed by emit_result for the doc's `meta.task.target`
                                     ("holdings": {holdings, totals}; "fund_positions": {positions, totals};
                                     see src/domain.ts). GT without `meta.task` is a holdings doc.
predictions/<doc_id>.fund_attrs.json optional, flat dict like gt["fund_attrs"]
predictions/<doc_id>.run.json        optional {usd_cost, latency_ms, turns, scripts, paid_calls, cache_hits, rereads,
                                     experiment_id, trace_id}

A doc with no holdings prediction scores zero on every row metric. Stdlib only.
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

DIM_KEYS = ["family", "style", "hierarchy", "numfmt", "length", "fund_type", "extras", "currency", "scanned", "edge",
            "accounting", "gains", "multi_fund", "target"]


def dims_of(meta):
    """Breakdown keys. Docs from before the realistic families carry none of the new keys; their defaults say what they
    are: a single-fund US GAAP statement (PRC CAS for dense_cn) with unrealised gains and a holdings target."""
    d = meta["dimensions"]
    cn = d.get("style") == "dense_cn"
    out = {k: str(d.get(k)) for k in DIM_KEYS if k not in ("edge", "currency", "scanned")}
    out["family"] = str(d.get("family") or ("dense_cn" if cn else "statement"))
    out["accounting"] = str(d.get("accounting") or ("prc_cas" if cn else "us_gaap"))
    out["gains"] = str(d.get("gains") or "unrealized")
    out["multi_fund"] = str(d.get("multi_fund") or "single")
    out["target"] = str((meta.get("task") or {}).get("target") or "holdings")
    out["currency"] = "mixed" if d.get("currency") == "mixed" or d.get("extras") == "multicurrency" else "single"
    out["scanned"] = str(d["scanned"])
    out["edge"] = str(bool(meta["edge_case"]))
    return out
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
            if f not in gh:
                continue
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
    rg_pairs = [(g[i], p[j]) for i, j, _ in pairs if g[i].get("realized_gain_loss")]
    rg_acc = ratio(sum(num(a["realized_gain_loss"]) == num(b.get("realized_gain_loss")) for a, b in rg_pairs), len(rg_pairs)) if rg_pairs else None
    n_g, n_p = len(g), len(p)
    rec, prec = ratio(exact, n_g), ratio(exact, n_p)
    expected = meta["expected_row_count"]
    comp = max(0.0, 1 - abs(ratio(n_p, expected) - 1)) if n_p else 0.0
    t_g, t_p = gt["totals"], pred.get("totals", {}) or {}
    tot = {}
    for k in ("totalCost", "totalFairValue", "totalPartnersCapital"):
        if k not in t_g:
            continue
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
        "zh_name_accuracy": zh_acc, "currency_accuracy": ccy_acc, "realized_accuracy": rg_acc,
        "totals": tot, "totals_ok": sum(tot.values()) / len(tot),
        "reconciled": tot["totalFairValue"] and tot["rows_sum_to_true_total"],
    }


FP_MONEY = ("commitment", "contributed", "distributions", "nav", "total_value")
FP_FIELDS = ("asset_class", "vintage", "commitment_date") + FP_MONEY + ("net_irr", "moic")


def fp_key(r):
    return norm_text(r.get("fund_name")), num(r.get("commitment"))


def match_positions(g, p):
    """(fund name, commitment) multiset match, then leftovers pair by name."""
    pool = defaultdict(list)
    for j, r in enumerate(p):
        pool[fp_key(r)].append(j)
    pairs, used, rest = [], set(), []
    for i, r in enumerate(g):
        c = pool.get(fp_key(r))
        if c:
            j = c.pop()
            pairs.append((i, j, True))
            used.add(j)
        else:
            rest.append(i)
    by_name = defaultdict(list)
    for j, r in enumerate(p):
        if j not in used:
            by_name[fp_key(r)[0]].append(j)
    for i in rest:
        c = by_name.get(fp_key(g[i])[0])
        if c:
            pairs.append((i, c.pop(), False))
    return pairs, sum(1 for x in pairs if x[2])


def score_fund_positions(gt, meta, pred):
    """Rows match per `match_positions`. Field accuracy covers every field the GT row prints; a not-meaningful cell
    (value null) matches only a null."""
    g, p = gt["positions"], pred.get("positions", []) or []
    pairs, exact = match_positions(g, p)
    fields_ok = fields_n = prov_ok = num_ok = num_n = raw_ok = 0
    for i, j, _ in pairs:
        gr, pr = g[i], p[j]
        for f in FP_FIELDS:
            if f not in gr:
                continue
            fields_n += 1
            gv = gr[f]
            if isinstance(gv, dict):
                fields_ok += num(gv) == num(pr.get(f)) if gv.get("value") is not None else num(pr.get(f)) is None
            else:
                fields_ok += norm_text(gv) == norm_text(pr.get(f))
        prov_ok += (pr.get("source") or {}).get("page") == gr["source"]["page"]
        for f in FP_MONEY:
            if f in gr:
                num_n += 1
                num_ok += num(pr.get(f)) == num(gr[f])
                raw_ok += raw_of(pr.get(f)) == raw_of(gr[f])
    n_g, n_p = len(g), len(p)
    rec, prec = ratio(exact, n_g), ratio(exact, n_p)
    t_g, t_p = gt["totals"], pred.get("totals", {}) or {}
    tot = {k: num(t_p.get(k)) == num(t_g[k]) for k in FP_MONEY if k in t_g}
    tot["schedulePages"] = set(t_g["schedulePages"]) == set(t_p.get("schedulePages", []) or [])
    key = "nav" if "nav" in t_g else "commitment"
    rows_sum = sum(num(r.get(key)) or 0 for r in p)
    tot["rows_sum_to_true_total"] = rows_sum == num(t_g[key])
    return {
        "precision": prec, "recall": rec, "f1": ratio(2 * prec * rec, prec + rec),
        "rows_gt": n_g, "rows_pred": n_p, "rows_exact": exact, "rows_paired": len(pairs),
        "field_accuracy": ratio(fields_ok, fields_n), "provenance_accuracy": ratio(prov_ok, len(pairs)),
        "numeric_exact": ratio(num_ok, num_n), "raw_exact": ratio(raw_ok, num_n),
        "completeness": max(0.0, 1 - abs(ratio(n_p, meta["expected_row_count"]) - 1)) if n_p else 0.0,
        "zh_name_accuracy": None, "currency_accuracy": None, "realized_accuracy": None,
        "totals": tot, "totals_ok": sum(tot.values()) / len(tot),
        "reconciled": tot.get(key, False) and tot["rows_sum_to_true_total"],
    }


SCORERS = {"holdings": score_holdings, "fund_positions": score_fund_positions}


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
           "completeness", "totals_ok", "reconciled", "zh_name_accuracy", "currency_accuracy", "realized_accuracy", "fund_attrs_accuracy", "usd_cost", "latency_ms", "turns", "scripts",
           "paid_calls", "cache_hits", "rereads"]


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
        target = (gt["meta"].get("task") or {}).get("target", "holdings")
        ph = load(Path(a.pred) / f"{did}.{target}.json")
        row = dict(ZERO) if ph is None else SCORERS[target](gt[target], gt["meta"], ph)
        if ph is None:
            rows = gt[target].get("holdings") or gt[target].get("positions") or []
            has = lambda f: 0.0 if any(h.get(f) for h in rows) else None
            row["zh_name_accuracy"], row["currency_accuracy"] = has("company_name_zh"), has("currency")
            row["realized_accuracy"] = has("realized_gain_loss")
        row["missing_prediction"] = ph is None
        pa = load(Path(a.pred) / f"{did}.fund_attrs.json")
        row["fund_attrs_accuracy"] = score_attrs(gt["fund_attrs"], pa) if pa is not None else None
        run = load(Path(a.pred) / f"{did}.run.json") or {}
        for k in ("usd_cost", "latency_ms", "turns", "scripts", "paid_calls", "cache_hits", "rereads", "experiment_id", "trace_id"):
            row[k] = run.get(k)
        row["dims"] = dims_of(gt["meta"])
        docs[did] = row
    rows = list(docs.values())
    report = {"n_docs": len(rows), "aggregate": {k: mean(rows, k) for k in METRICS}, "by_dimension": {}, "docs": docs}
    counted = [r for r in rows if r.get("paid_calls") is not None and r.get("rereads") is not None]
    paid = sum(r["paid_calls"] for r in counted)
    report["aggregate"]["reread_rate"] = sum(r["rereads"] for r in counted) / paid if paid else None
    for dim in DIM_KEYS:
        groups = defaultdict(list)
        for r in rows:
            groups[r["dims"][dim]].append(r)
        report["by_dimension"][dim] = {v: {"n": len(rs), **{k: mean(rs, k) for k in METRICS}} for v, rs in sorted(groups.items())}
    cols = ["recall", "precision", "field_accuracy", "provenance_accuracy", "numeric_exact", "completeness", "totals_ok", "reconciled", "zh_name_accuracy", "currency_accuracy", "realized_accuracy", "usd_cost"]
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
