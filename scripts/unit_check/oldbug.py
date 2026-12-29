"""Would the check have caught the real bug (a company number read as a "000" mark) without
the fix for it? Reads bank_bench's cached page choice for Reliance and Methodist with the
old pattern put back.

    uv run python scripts/unit_check/oldbug.py DATA_DIR CACHE_DIR
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from informant.sources import scan_table
from informant.sources.scan_backfill import read_filing
from informant.sources.scan_ocr import ScanPdf


def main(data: str, cache: str) -> None:
    old = re.compile(r"(£|\$|€|e|f)?\s*['’`]?\s*(?<![\d,.])000|thousands", re.I)
    scan_table.UNIT_PATTERNS[1] = (old, "thousands")
    for number, sector in (("00068835", "bank"), ("00006369", "insurer")):
        for path in sorted((Path(data) / number).glob("*.pdf")):
            cached = json.loads(next(Path(cache).glob(f"{number}_{path.stem}_scan*.json")).read_text("utf-8"))
            for engine in ("tess4", "tess6"):
                readings = read_filing(ScanPdf(path.read_bytes()), cached["pages"], engine, sector)["readings"]
                shown = {k: f"{r['value']:,.0f}{' DOUBTED' if r['unit_doubt'] else ''}"
                         for k, r in readings.items() if k.endswith("/cur") and r["value"] is not None}
                print(number, path.stem, engine, shown, flush=True)


if __name__ == "__main__":
    main(*sys.argv[1:])
