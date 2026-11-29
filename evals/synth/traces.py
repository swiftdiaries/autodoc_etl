#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["duckdb", "langsmith"]
# ///
"""Fetch eval traces from LangSmith into a local DuckDB file for the review UI.

    uv run evals/synth/traces.py fetch [--experiment <id> | --pred evals/synth/pred] [--db evals/synth/traces.duckdb]
    uv run evals/synth/traces.py selftest

fetch reads LANGSMITH_API_KEY (and optionally LANGSMITH_PROJECT, default autodoc-etl-eval, and LANGSMITH_ENDPOINT) from
the environment. Re-running it replaces runs by id, so it is safe to repeat. The review server reads the views
`trace_summary` and `trace_spans` defined here.
"""
import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path

import duckdb

SYNTH = Path(__file__).resolve().parent
DEFAULT_DB = SYNTH / "traces.duckdb"
DEFAULT_PRED = SYNTH / "pred"
FIXTURE = SYNTH / "fixtures" / "trace_runs.json"

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS runs (
	id VARCHAR PRIMARY KEY, trace_id VARCHAR, parent_run_id VARCHAR, name VARCHAR, run_type VARCHAR,
	start_time TIMESTAMP, end_time TIMESTAMP, error VARCHAR, tags VARCHAR[],
	metadata JSON, inputs JSON, outputs JSON,
	op VARCHAR, schema VARCHAR, item_ref VARCHAR, cache_hit BOOLEAN, usd_cost DOUBLE,
	input_tokens BIGINT, output_tokens BIGINT
);

-- One llm call is a run_type 'llm' span named 'llm <op>'. 'agent model call' spans are the agent's own turns.
CREATE OR REPLACE VIEW llm_calls AS
SELECT *, run_type = 'llm' AND name LIKE 'llm %' AS is_llm_op,
	coalesce(cache_hit, false) AS cached,
	row_number() OVER (PARTITION BY trace_id, item_ref, coalesce(cache_hit, false) ORDER BY start_time, id) AS nth_same_ref
FROM runs;

CREATE OR REPLACE VIEW trace_summary AS
WITH llm AS (SELECT * FROM llm_calls WHERE is_llm_op),
tools AS (SELECT trace_id, op, count(*) AS n FROM runs WHERE run_type = 'tool' AND name LIKE 'tool %' GROUP BY ALL),
tool_json AS (SELECT trace_id, to_json(map(list(op ORDER BY op), list(n ORDER BY op))) AS tool_calls_by_op, sum(n) AS tool_calls FROM tools GROUP BY trace_id),
llm_agg AS (
	SELECT trace_id, count(*) AS llm_calls, count(*) FILTER (WHERE cached) AS cache_hits,
		count(*) FILTER (WHERE NOT cached) AS paid_calls,
		count(*) FILTER (WHERE NOT cached AND item_ref IS NOT NULL AND nth_same_ref > 1) AS rereads,
		coalesce(sum(usd_cost), 0) AS usd_cost,
		coalesce(sum(input_tokens), 0) AS input_tokens, coalesce(sum(output_tokens), 0) AS output_tokens
	FROM llm GROUP BY trace_id)
SELECT t.trace_id,
	count(*) FILTER (WHERE t.name LIKE 'agent turn %') AS turns,
	count(*) FILTER (WHERE t.name = 'codemode script') AS scripts,
	coalesce(max(j.tool_calls), 0) AS tool_calls,
	coalesce(max(j.tool_calls_by_op), '{}'::JSON) AS tool_calls_by_op,
	coalesce(max(l.llm_calls), 0) AS llm_calls, coalesce(max(l.cache_hits), 0) AS cache_hits,
	coalesce(max(l.paid_calls), 0) AS paid_calls, coalesce(max(l.rereads), 0) AS rereads,
	coalesce(max(l.usd_cost), 0) AS usd_cost,
	coalesce(max(l.input_tokens), 0) AS input_tokens, coalesce(max(l.output_tokens), 0) AS output_tokens,
	count(*) FILTER (WHERE t.error IS NOT NULL) AS errors,
	date_diff('millisecond', min(t.start_time), max(t.end_time)) AS latency_ms
FROM runs t LEFT JOIN tool_json j USING (trace_id) LEFT JOIN llm_agg l USING (trace_id)
GROUP BY t.trace_id;

CREATE OR REPLACE VIEW trace_spans AS
WITH RECURSIVE ranked AS (
	SELECT *, row_number() OVER (PARTITION BY trace_id, parent_run_id ORDER BY start_time, id) AS rk FROM runs
),
tree AS (
	SELECT r.*, 0 AS depth, lpad(r.rk::VARCHAR, 6, '0') AS path FROM ranked r
	WHERE r.parent_run_id IS NULL OR r.parent_run_id NOT IN (SELECT id FROM runs)
	UNION ALL
	SELECT c.*, p.depth + 1, p.path || '.' || lpad(c.rk::VARCHAR, 6, '0') FROM ranked c JOIN tree p ON c.parent_run_id = p.id
)
SELECT trace_id, id, parent_run_id, depth, name, run_type, op, item_ref, cache_hit, usd_cost, input_tokens, output_tokens, error,
	start_time, end_time, date_diff('millisecond', start_time, end_time) AS duration_ms,
	row_number() OVER (PARTITION BY trace_id ORDER BY path) AS seq
FROM tree;
"""

COLUMNS = ["id", "trace_id", "parent_run_id", "name", "run_type", "start_time", "end_time", "error", "tags",
	"metadata", "inputs", "outputs", "op", "schema", "item_ref", "cache_hit", "usd_cost", "input_tokens", "output_tokens"]


def _ts(v):
	if v is None or isinstance(v, datetime):
		return v
	return datetime.fromisoformat(str(v).replace("Z", "+00:00"))


def _json(v):
	return json.dumps(v, default=str) if v is not None else None


def _num(v, cast):
	return cast(v) if v is not None else None


def parse_run(r: dict) -> dict:
	"""LangSmith run dict (SDK model_dump or REST JSON) to a `runs` row. Pure."""
	meta = r.get("metadata") or (r.get("extra") or {}).get("metadata") or {}
	outputs = r.get("outputs") or {}
	usage = outputs.get("usage_metadata") or {}
	hit = meta.get("autodoc.cache.hit")
	return {
		"id": str(r["id"]), "trace_id": str(r.get("trace_id") or r["id"]),
		"parent_run_id": str(r["parent_run_id"]) if r.get("parent_run_id") else None,
		"name": r.get("name"), "run_type": r.get("run_type"),
		"start_time": _ts(r.get("start_time")), "end_time": _ts(r.get("end_time")),
		"error": r.get("error") or None, "tags": list(r.get("tags") or []),
		"metadata": _json(meta), "inputs": _json(r.get("inputs")), "outputs": _json(outputs or None),
		"op": meta.get("autodoc.op"), "schema": meta.get("autodoc.schema"), "item_ref": meta.get("autodoc.item_ref"),
		"cache_hit": bool(hit) if hit is not None else None,
		"usd_cost": _num(meta.get("autodoc.usd_cost"), float),
		"input_tokens": _num(usage.get("input_tokens"), int), "output_tokens": _num(usage.get("output_tokens"), int),
	}


def connect(path) -> duckdb.DuckDBPyConnection:
	con = duckdb.connect(str(path))
	con.execute(SCHEMA_SQL)
	return con


def upsert(con, runs: list[dict]) -> int:
	rows = [parse_run(r) for r in runs]
	con.executemany(f"INSERT OR REPLACE INTO runs ({', '.join(COLUMNS)}) VALUES ({', '.join('?' * len(COLUMNS))})",
		[[row[c] for c in COLUMNS] for row in rows])
	return len(rows)


def trace_ids_from_pred(pred: Path) -> list[str]:
	ids = []
	for f in sorted(pred.glob("*.run.json")):
		t = (json.loads(f.read_text()) or {}).get("trace_id")
		if t:
			ids.append(t)
	return ids


def _dump(run):
	return run.model_dump(mode="json") if hasattr(run, "model_dump") else run.dict()


def fetch_runs(project: str, trace_ids=(), experiment=None):
	"""Network edge. Yields run dicts for every run of the given traces, or of the traces tagged with the experiment."""
	from langsmith import Client
	client = Client(api_url=os.environ.get("LANGSMITH_ENDPOINT") or None)
	ids = list(trace_ids)
	if experiment:
		roots = client.list_runs(project_name=project, is_root=True, filter=f'has(tags, "experiment_id:{experiment}")', select=["trace_id"])
		ids += [str(r.trace_id) for r in roots]
	for tid in dict.fromkeys(ids):
		for run in client.list_runs(project_name=project, trace_id=tid):
			yield _dump(run)


def cmd_fetch(a):
	if not os.environ.get("LANGSMITH_API_KEY"):
		sys.exit("LANGSMITH_API_KEY is not set")
	project = os.environ.get("LANGSMITH_PROJECT", "autodoc-etl-eval")
	ids = [] if a.experiment else trace_ids_from_pred(Path(a.pred))
	if not a.experiment and not ids:
		sys.exit(f"no trace_id found in {a.pred}/*.run.json; pass --experiment or run run-eval with tracing on")
	con = connect(a.db)
	n = upsert(con, list(fetch_runs(project, ids, a.experiment)))
	t = con.execute("SELECT count(*) FROM trace_summary").fetchone()[0]
	print(f"upserted {n} runs, {t} traces in {a.db}")


def selftest():
	runs = json.loads(FIXTURE.read_text())
	con = connect(":memory:")
	assert upsert(con, runs) == len(runs)
	assert upsert(con, runs) == len(runs)
	assert con.execute("SELECT count(*) FROM runs").fetchone()[0] == len(runs), "upsert must be idempotent"
	cur = con.execute("SELECT * FROM trace_summary WHERE trace_id = 't1'")
	s = dict(zip([d[0] for d in cur.description], cur.fetchone()))
	want = {"turns": 2, "scripts": 2, "tool_calls": 3, "llm_calls": 4, "cache_hits": 1, "paid_calls": 3, "rereads": 1,
		"errors": 1, "input_tokens": 300, "output_tokens": 60, "latency_ms": 20000}
	for k, v in want.items():
		assert s[k] == v, f"{k}: got {s[k]!r}, want {v!r}"
	assert abs(s["usd_cost"] - 0.03) < 1e-9, s["usd_cost"]
	assert json.loads(s["tool_calls_by_op"]) == {"extract_cells": 2, "read_page": 1}, s["tool_calls_by_op"]
	spans = con.execute("SELECT depth, name, item_ref, cache_hit FROM trace_spans WHERE trace_id = 't1' ORDER BY seq").fetchall()
	assert spans[0][:2] == (0, "job"), spans[0]
	assert [d for d, *_ in spans][:4] == [0, 1, 2, 2], spans[:4]
	assert max(d for d, *_ in spans) == 4, "llm spans sit under tool spans"
	assert len(spans) == len(runs)
	print(f"selftest ok: {len(runs)} runs, summary {json.dumps({k: s[k] for k in want}, default=str)}")


if __name__ == "__main__":
	ap = argparse.ArgumentParser()
	sub = ap.add_subparsers(dest="cmd", required=True)
	f = sub.add_parser("fetch")
	f.add_argument("--experiment")
	f.add_argument("--pred", default=str(DEFAULT_PRED))
	f.add_argument("--db", default=str(DEFAULT_DB))
	sub.add_parser("selftest")
	a = ap.parse_args()
	cmd_fetch(a) if a.cmd == "fetch" else selftest()
