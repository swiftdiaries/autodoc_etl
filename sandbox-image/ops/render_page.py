# /// script
# requires-python = ">=3.11"
# dependencies = ["pymupdf>=1.24"]
# ///
"""Rasterise one page to artifacts/image-<n>.png and print its ref. Args: {"page": n, "dpi"?: 150}."""
from __future__ import annotations

import warnings

warnings.filterwarnings("ignore")

import pymupdf

from autodoc_ops import ARTIFACTS, INPUT, args, emit, image_path


def main() -> None:
    a = args()
    n = int(a["page"])
    dpi = int(a.get("dpi") or 150)
    ARTIFACTS.mkdir(exist_ok=True)
    doc = pymupdf.open(INPUT)
    if not 1 <= n <= len(doc):
        raise SystemExit(f"page {n} out of range 1..{len(doc)}")
    doc[n - 1].get_pixmap(dpi=dpi).save(image_path(n))
    emit(f"image:{n}")


if __name__ == "__main__":
    main()
