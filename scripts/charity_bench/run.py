"""Run the scanned-accounts back-fill on downloaded filings and print the charity figures.

    uv run --extra scan python scripts/charity_bench/run.py bench-data/03690871

The folder is one made by fetch.py (claude-config/research/pdf-accounts/bench). OCR readings are
cached in readings.json beside the PDFs; bumping scan_backfill.VERSION reads them again.
"""

from __future__ import annotations

import json
import sys
from datetime import date
from functools import partial
from pathlib import Path

from informant.sources.scan_backfill import Filing, backfill


class JsonCache:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.data = json.loads(path.read_text()) if path.exists() else {}

    def get(self, key: str):
        return self.data.get(key)

    def put(self, key: str, value) -> None:
        self.data[key] = value
        self.path.write_text(json.dumps(self.data))


def main() -> None:
    folder = Path(sys.argv[1])
    filings = [Filing(date.fromisoformat(p.stem), None, p.name, p.stem, partial(p.read_bytes))
               for p in sorted(folder.glob("*.pdf"), reverse=True)]
    periods, notes = backfill(filings, cache=JsonCache(folder / "readings.json"),
                              progress=lambda m: print(m, flush=True))
    for p in periods:
        print(p["period_end"], p["currency"], p["source_url"], "pages", p["pages"])
        for field, value in p.items():
            if field.startswith(("charity", "turnover", "profit", "net_assets", "cash", "operating")):
                print(f"    {field:20} {value:>16,.0f}{'  UNVERIFIED' if field in p['unverified'] else ''}")
    for note in notes + [n for p in periods for n in p["notes"]]:
        print("note:", note)


if __name__ == "__main__":
    main()
