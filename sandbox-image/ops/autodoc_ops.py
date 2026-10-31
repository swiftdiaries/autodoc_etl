"""Shared by the doc ops. Every path is workspace-relative; the cwd is the workspace root."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

INPUT = Path("input.pdf")
ARTIFACTS = Path("artifacts")

UNIT_PATTERNS: list[tuple[re.Pattern[str], int]] = [
    (re.compile(r"in\s+billions|十亿", re.I), 1_000_000_000),
    (re.compile(r"in\s+millions|百万", re.I), 1_000_000),
    (re.compile(r"万元|RMB\s*10,000|10,000s", re.I), 10_000),
    (re.compile(r"in\s+thousands|\(?\s*000'?s?\s*\)?|'000|千元", re.I), 1_000),
]

NUMERIC_CELL = re.compile(r"^[\s$€£¥(]*-?[\d,]+(\.\d+)?\s*%?\)?\s*$")


def args() -> dict:
    return json.loads(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1] else {}


def emit(value) -> None:
    sys.stdout.write(json.dumps(value, ensure_ascii=False))
    sys.stdout.write("\n")


def detect_unit(text: str) -> int | None:
    for pattern, unit in UNIT_PATTERNS:
        if pattern.search(text):
            return unit
    return None


def clean_cell(cell) -> str:
    return re.sub(r"\s+", " ", str(cell)).strip() if cell is not None else ""


def is_numeric(cell: str) -> bool:
    return bool(cell) and bool(NUMERIC_CELL.match(cell)) and any(ch.isdigit() for ch in cell)


def page_text_path(n: int) -> Path:
    return ARTIFACTS / f"page-{n}.txt"


def table_path(n: int, i: int) -> Path:
    return ARTIFACTS / f"table-{n}-{i}.json"


def image_path(n: int) -> Path:
    return ARTIFACTS / f"image-{n}.png"
