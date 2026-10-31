#!/usr/bin/env python3
"""Local review UI for the synthetic eval: PDF | ground truth | prediction, with annotations.

    python3 evals/synth/review/server.py [--port 8765] [--pred evals/synth/pred]

Stdlib only. Annotations are written to evals/synth/annotations/<doc_id>.json.
"""
import argparse
import json
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SYNTH = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SYNTH))
from score import fv, match_rows, norm_text  # noqa: E402  pairing must stay identical to the scorer

ID = re.compile(r"^[A-Za-z0-9_-]+$")
PRED = SYNTH / "pred"
ANN = SYNTH / "annotations"


def read(p):
	return json.loads(p.read_text()) if p.exists() else None


def raw_n(h, k):
	return re.sub(r"[$\s]", "", str((h.get(k) or {}).get("raw", "")))


def diff(g, p):
	"""Field names that differ between a paired GT and pred row."""
	d = []
	if norm_text(g.get("company_name")) != norm_text(p.get("company_name")):
		d.append("name")
	if norm_text(g.get("instrument_type")) != norm_text(p.get("instrument_type")):
		d.append("instrument")
	for k, f in (("total_cost", "cost"), ("fair_value", "fair_value")):
		if (g.get(k) or {}).get("value") != (p.get(k) or {}).get("value"):
			d.append(f)
		elif raw_n(g, k) != raw_n(p, k):
			d.append(f + "_raw")
	if g.get("currency") and p.get("currency") and g["currency"] != p["currency"]:
		d.append("currency")
	if (g.get("source") or {}).get("page") != (p.get("source") or {}).get("page"):
		d.append("page")
	if g.get("company_name_zh") and norm_text(g.get("company_name_zh")) != norm_text(p.get("company_name_zh")):
		d.append("name_zh")
	return d


def ids():
	return sorted(f.stem for f in (SYNTH / "gt").glob("*.json"))


def doc(did):
	gt = read(SYNTH / "gt" / f"{did}.json")
	pred = read(PRED / f"{did}.holdings.json")
	g = gt["holdings"]["holdings"]
	p = (pred or {}).get("holdings") or []
	pairs, _ = match_rows(g, p) if pred else ([], 0)
	pm = {i: (j, ex) for i, j, ex in pairs}
	rows, used = [], set()
	for i, h in enumerate(g):
		j, ex = pm.get(i, (None, False))
		pr = p[j] if j is not None else None
		if j is not None:
			used.add(j)
		rows.append({"key": f"g{i}", "gt": h, "pred": pr, "exact": ex, "diff": diff(h, pr) if pr else [], "page": (h.get("source") or {}).get("page")})
	for j, h in enumerate(p):
		if j not in used:
			rows.append({"key": f"p{j}", "gt": None, "pred": h, "exact": False, "diff": [], "page": (h.get("source") or {}).get("page")})
	rep = (read(PRED / "report.json") or {}).get("docs", {}).get(did)
	return {
		"id": did, "rows": rows, "metrics": rep, "run": read(PRED / f"{did}.run.json"),
		"has_pred": pred is not None, "gt_totals": gt["holdings"].get("totals"), "pred_totals": (pred or {}).get("totals"),
		"fund_attrs": gt.get("fund_attrs"), "pdf": (SYNTH / "corpus" / f"{did}.pdf").exists(),
		"annotation": read(ANN / f"{did}.json") or {"verdict": None, "note": "", "rows": {}},
	}


def summary():
	out = []
	rep = (read(PRED / "report.json") or {}).get("docs", {})
	for did in ids():
		a = read(ANN / f"{did}.json") or {}
		m = rep.get(did) or {}
		out.append({"id": did, "missing_prediction": not (PRED / f"{did}.holdings.json").exists(), "f1": m.get("f1"),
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
		b = body if isinstance(body, bytes) else json.dumps(body).encode()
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
	a = ap.parse_args()
	PRED = Path(a.pred).resolve()
	print(f"review UI on http://127.0.0.1:{a.port}")
	ThreadingHTTPServer(("127.0.0.1", a.port), H).serve_forever()
