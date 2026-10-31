# /// script
# requires-python = ">=3.11"
# dependencies = ["pymupdf>=1.24", "pdfplumber>=0.11"]
# ///
"""Run agent Python. Args: {"job": "artifacts/py-<id>.json"}; that file holds {"code", "items"} with refs already
resolved to content by the host. The code sees ITEMS and assigns RESULT, which is printed as JSON."""
from __future__ import annotations

import json
import warnings
from pathlib import Path

warnings.filterwarnings("ignore")

from autodoc_ops import args, emit


def main() -> None:
    job = json.loads(Path(args()["job"]).read_text())
    scope: dict = {"ITEMS": job.get("items", []), "RESULT": None, "__name__": "__autodoc__"}
    exec(compile(job["code"], "<py>", "exec"), scope)
    emit(scope.get("RESULT"))


if __name__ == "__main__":
    main()
