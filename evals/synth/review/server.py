#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["duckdb"]
# ///
"""Local review UI for the synthetic eval: PDF | ground truth | prediction, with annotations.

    uv run evals/synth/review/server.py [--port 8765] [--pred evals/synth/pred]

Set AUTODOC_LANGSMITH_TRACE_URL to a URL template containing {trace_id} or {trace_uuid} (both the UUID) to link each
doc's trace; without it the trace id is shown for copying.

Pass --db (default evals/synth/traces.duckdb, built by `evals/synth/traces.py fetch`) to show each doc's trace summary and
spans; without the file the trace panel is absent. Annotations are written to evals/synth/annotations/<doc_id>.json.
"""
import argparse
import json
import os
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SYNTH = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SYNTH))
from score import FP_FIELDS, match_rows, match_positions, norm_text, num  # noqa: E402  pairing must stay identical to the scorer

ID = re.compile(r"^[A-Za-z0-9_-]+$")
PRED = SYNTH / "pred"
DB = SYNTH / "traces.duckdb"
ANN = SYNTH / "annotations"


def read(p):
	return json.loads(p.read_text()) if p.exists() else None


def raw_n(h, k):
	return re.sub(r"[$\s]", "", str((h.get(k) or {}).get("raw", "")))


HOLDING_COLS = [("company_name", "company"), ("instrument_type", "instrument"), ("total_cost", "cost"),
	("fair_value", "fair value"), ("realized_gain_loss", "realized"), ("currency", "ccy")]
POSITION_COLS = [("fund_name", "fund")] + [(k, k.replace("_", " ")) for k in FP_FIELDS]


def target_of(gt):
	return (gt["meta"].get("task") or {}).get("target", "holdings")


def rows_of(result, target):
	return (result or {}).get("positions" if target == "fund_positions" else "holdings") or []


def diff_fields(g, p, cols):
	"""Generic diff for targets other than holdings: every column the GT row prints, compared as the scorer does."""
	d = []
	for k, _ in cols:
		if k not in g:
			continue
		gv, pv = g[k], p.get(k)
		if isinstance(gv, dict):
			if num(gv) != num(pv) or (gv.get("value") is None) != (num(pv) is None):
				d.append(k)
			elif raw_n(g, k) != raw_n(p, k):
				d.append(k + "_raw")
		elif norm_text(gv) != norm_text(pv):
			d.append(k)
	if (g.get("source") or {}).get("page") != (p.get("source") or {}).get("page"):
		d.append("page")
	return d


def diff(g, p):
	"""Field names that differ between a paired GT and pred row."""
	d = []
	if norm_text(g.get("company_name")) != norm_text(p.get("company_name")):
		d.append("company_name")
	if norm_text(g.get("instrument_type")) != norm_text(p.get("instrument_type")):
		d.append("instrument_type")
	for k in ("total_cost", "fair_value", "realized_gain_loss"):
		if k not in g and k != "fair_value":
			continue
		if (g.get(k) or {}).get("value") != (p.get(k) or {}).get("value"):
			d.append(k)
		elif raw_n(g, k) != raw_n(p, k):
			d.append(k + "_raw")
	if g.get("currency") and p.get("currency") and g["currency"] != p["currency"]:
		d.append("currency")
	if (g.get("source") or {}).get("page") != (p.get("source") or {}).get("page"):
		d.append("page")
	if g.get("company_name_zh") and norm_text(g.get("company_name_zh")) != norm_text(p.get("company_name_zh")):
		d.append("name_zh")
	return d


def trace_of(run):
	"""Summary and ordered spans for the run's trace from the local DuckDB, or None when there is no db or no such trace."""
	tid = (run or {}).get("trace_id")
	if not tid or not DB.exists():
		return None
	import duckdb
	try:
		con = duckdb.connect(str(DB), read_only=True)
	except duckdb.Error:
		return None
	try:
		def rows(sql):
			cur = con.execute(sql, [tid])
			names = [d[0] for d in cur.description]
			return [dict(zip(names, r)) for r in cur.fetchall()]
		summary = rows("SELECT * FROM trace_summary WHERE trace_id = ?")
		if not summary:
			return None
		s = summary[0]
		s["tool_calls_by_op"] = json.loads(s["tool_calls_by_op"])
		return {"summary": s, "spans": rows("SELECT * EXCLUDE (trace_id, id, parent_run_id) FROM trace_spans WHERE trace_id = ? ORDER BY seq")}
	except duckdb.Error:
		return None
	finally:
		con.close()


def ids():
	return sorted(f.stem for f in (SYNTH / "gt").glob("*.json"))


def doc(did):
	gt = read(SYNTH / "gt" / f"{did}.json")
	target = target_of(gt)
	pred = read(PRED / f"{did}.{target}.json")
	g = rows_of(gt[target], target)
	p = rows_of(pred, target)
	positions = target == "fund_positions"
	cols = POSITION_COLS if positions else HOLDING_COLS
	cols = [c for c in cols if any(c[0] in r for r in g + p)]
	pairs, _ = ((match_positions if positions else match_rows)(g, p)) if pred else ([], 0)
	pm = {i: (j, ex) for i, j, ex in pairs}
	rows, used = [], set()
	for i, h in enumerate(g):
		j, ex = pm.get(i, (None, False))
		pr = p[j] if j is not None else None
		if j is not None:
			used.add(j)
		d = (diff_fields(h, pr, cols) if positions else diff(h, pr)) if pr else []
		rows.append({"key": f"g{i}", "gt": h, "pred": pr, "exact": ex, "diff": d, "page": (h.get("source") or {}).get("page")})
	for j, h in enumerate(p):
		if j not in used:
			rows.append({"key": f"p{j}", "gt": None, "pred": h, "exact": False, "diff": [], "page": (h.get("source") or {}).get("page")})
	rep = (read(PRED / "report.json") or {}).get("docs", {}).get(did)
	run = read(PRED / f"{did}.run.json")
	return {
		"trace": trace_of(run),
		"id": did, "target": target, "task": gt["meta"].get("task") or {"target": "holdings"}, "columns": cols, "rows": rows, "metrics": rep, "run": run,
		"has_pred": pred is not None, "gt_totals": gt[target].get("totals"), "pred_totals": (pred or {}).get("totals"),
		"fund_attrs": gt.get("fund_attrs"), "pdf": (SYNTH / "corpus" / f"{did}.pdf").exists(),
		"annotation": read(ANN / f"{did}.json") or {"verdict": None, "note": "", "rows": {}},
		"trace_url_template": os.environ.get("AUTODOC_LANGSMITH_TRACE_URL"),
	}


def summary():
	out = []
	rep = (read(PRED / "report.json") or {}).get("docs", {})
	for did in ids():
		a = read(ANN / f"{did}.json") or {}
		m = rep.get(did) or {}
		target = target_of(read(SYNTH / "gt" / f"{did}.json"))
		out.append({"id": did, "missing_prediction": not (PRED / f"{did}.{target}.json").exists(), "f1": m.get("f1"),
			"verdict": a.get("verdict"), "annotated": sum(1 for r in (a.get("rows") or {}).values() if r.get("status"))})
	return out


def tags():
	t = {}
	for f in ANN.glob("*.json"):
		for r in (read(f) or {}).get("rows", {}).values():
			if r.get("tag"):
				t[r["tag"]] = t.get(r["tag"], 0) + 1
	return [k for k, _ in sorted(t.items(), key=lambda kv: -kv[1])]


class H(BaseHTTPRequestHandler):
	def send(self, code, body, ctype="application/json"):
		b = body if isinstance(body, bytes) else json.dumps(body, default=str).encode()
		self.send_response(code)
		self.send_header("Content-Type", ctype)
		self.send_header("Content-Length", str(len(b)))
		self.end_headers()
		self.wfile.write(b)

	def do_GET(self):
		path = self.path.split("?")[0]
		if path == "/":
			return self.send(200, (Path(__file__).parent / "index.html").read_bytes(), "text/html; charset=utf-8")
		if path == "/api/docs":
			return self.send(200, summary())
		if path == "/api/tags":
			return self.send(200, tags())
		m = re.match(r"^/api/doc/([^/]+)$", path)
		if m and ID.match(m[1]) and m[1] in ids():
			return self.send(200, doc(m[1]))
		m = re.match(r"^/pdf/([^/]+)$", path)
		if m and ID.match(m[1]) and (SYNTH / "corpus" / f"{m[1]}.pdf").exists():
			return self.send(200, (SYNTH / "corpus" / f"{m[1]}.pdf").read_bytes(), "application/pdf")
		self.send(404, {"error": "not found"})

	def do_PUT(self):
		m = re.match(r"^/api/annotation/([^/]+)$", self.path)
		if not (m and ID.match(m[1]) and m[1] in ids()):
			return self.send(404, {"error": "not found"})
		try:
			body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
			assert isinstance(body, dict) and isinstance(body.get("rows", {}), dict)
		except (ValueError, AssertionError):
			return self.send(400, {"error": "bad json"})
		ANN.mkdir(exist_ok=True)
		tmp = ANN / f".{m[1]}.tmp"
		tmp.write_text(json.dumps(body, indent="\t", ensure_ascii=False) + "\n")
		tmp.replace(ANN / f"{m[1]}.json")
		self.send(200, {"ok": True})

	def log_message(self, *a):
		pass


if __name__ == "__main__":
	ap = argparse.ArgumentParser()
	ap.add_argument("--port", type=int, default=8765)
	ap.add_argument("--pred", default=str(PRED))
	ap.add_argument("--db", default=str(DB))
	a = ap.parse_args()
	PRED = Path(a.pred).resolve()
	DB = Path(a.db).resolve()
	print(f"review UI on http://127.0.0.1:{a.port}")
	ThreadingHTTPServer(("127.0.0.1", a.port), H).serve_forever()
