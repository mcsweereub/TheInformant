"""The rows the table parser gets from a page, to see why a figure was missed.

    uv run python scripts/bank_bench/rows.py DATA_DIR NUMBER DATE ENGINE PAGE...

ENGINE is tess4, tess6 or rapid. Pages are 1-based scan pages.
"""

from __future__ import annotations

import sys
from pathlib import Path

from informant.sources.scan_backfill import _table
from informant.sources.scan_ocr import ScanPdf


def main(data: str, number: str, date: str, engine: str, *pages: str) -> None:
    pdf = ScanPdf((Path(data) / number / f"{date}.pdf").read_bytes())
    for page in map(int, pages):
        table, _ = _table(pdf, page - 1, engine, ())
        print(f"--- page {page} ({engine})")
        if table is None:
            print("no table")
            continue
        print(f"unit {table.unit}, columns {[name for _, name in table.columns]}, unsure {table.unsure}")
        for row in table.rows:
            print(f"{row.label!r}  " + "  ".join(f"[{c}]{v[2]}" for c, v in sorted(row.values.items())))


if __name__ == "__main__":
    main(*sys.argv[1:])
