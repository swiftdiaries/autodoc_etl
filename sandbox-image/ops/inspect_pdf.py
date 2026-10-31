# /// script
# requires-python = ">=3.11"
# dependencies = ["pymupdf>=1.24", "pdfplumber>=0.11"]
# ///
"""Profile input.pdf into artifacts/ and print a DocProfile (src/domain.ts).

Per page: artifacts/page-<n>.txt holds the text layer, artifacts/table-<n>-<i>.json each table pdfplumber finds.
pdfplumber owns table cells because pymupdf's find_tables drops the spaces inside ReportLab cells; pymupdf owns
text, page count and rasterisation. A table's `rows` counts rows with a numeric cell, which is the candidate holding
count validate compares against (group labels and wrapped names have none).
"""
from __future__ import annotations

import json
import warnings

warnings.filterwarnings("ignore")

import pdfplumber
import pymupdf

from autodoc_ops import ARTIFACTS, INPUT, clean_cell, detect_unit, emit, is_numeric, page_text_path, table_path

TEXT_STRATEGY = {"vertical_strategy": "text", "horizontal_strategy": "text", "snap_tolerance": 4}
MIN_TEXT_CHARS = 20


def tables_of(page: pdfplumber.page.Page) -> list[list[list[str]]]:
    found = page.extract_tables()
    if not found:
        found = page.extract_tables(TEXT_STRATEGY)
    tables = []
    for raw in found:
        rows = [[clean_cell(c) for c in row] for row in raw if row and any(c for c in row)]
        if len(rows) >= 2 and any(is_numeric(c) for row in rows for c in row):
            tables.append(rows)
    return tables


def main() -> None:
    ARTIFACTS.mkdir(exist_ok=True)
    doc = pymupdf.open(INPUT)
    pages = []
    with pdfplumber.open(INPUT) as plumber:
        for index, page in enumerate(doc):
            n = index + 1
            text = page.get_text("text")
            lines = [line.strip() for line in text.splitlines() if line.strip()]
            page_text_path(n).write_text(text)
            has_text = len(text.strip()) >= MIN_TEXT_CHARS
            tables = []
            if has_text:
                for i, rows in enumerate(tables_of(plumber.pages[index])):
                    ref = f"table:{n}:{i}"
                    table_path(n, i).write_text(json.dumps({"ref": ref, "page": n, "rows": rows}, ensure_ascii=False))
                    tables.append({"ref": ref, "rows": sum(1 for r in rows if any(is_numeric(c) for c in r)), "header": rows[0]})
            profile = {"n": n, "hasTextLayer": has_text, "chars": len(text.strip()), "tables": tables, "head": lines[:6]}
            unit = detect_unit(" ".join(lines[:8]))
            if unit is not None:
                profile["unit"] = unit
            pages.append(profile)
    result = {"pageCount": len(doc), "pages": pages}
    producer = doc.metadata.get("producer")
    if producer:
        result["producer"] = producer
    (ARTIFACTS / "profile.json").write_text(json.dumps(result, ensure_ascii=False))
    emit(result)


if __name__ == "__main__":
    main()
