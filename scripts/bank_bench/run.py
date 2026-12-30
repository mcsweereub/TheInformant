"""Run the app's scanned-accounts pipeline over the downloaded filings.

    uv run python scripts/bank_bench/run.py DATA_DIR CACHE_DIR OUT_JSON [NUMBER...]

No key and no network: the PDFs are read from DATA_DIR. CACHE_DIR keeps the chosen pages and
each engine's readings per filing, as the app's cache does; use an empty one after a change to
the reading rules.
"""

from __future__ import annotations

import json
import sys
import time
from datetime import date
from functools import partial
from pathlib import Path

from informant.sources.scan_backfill import Filing, backfill

# From the SIC codes on each Companies House record (sector_of in informant.sectors).
SECTORS = {"09446231": "bank", "00068835": "bank", "01179980": "insurer", "00006369": "insurer",
           "00078768": "insurer", "00240822": "bank", "02943300": "bank", "07972522": "bank"}


class FileCache:
    def __init__(self, root: Path) -> None:
        self.root = root
        root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        return self.root / (key.replace("/", "_").replace("#", "_") + ".json")

    def get(self, key: str):
        path = self._path(key)
        return json.loads(path.read_text("utf-8")) if path.exists() else None

    def put(self, key: str, value) -> None:
        self._path(key).write_text(json.dumps(value, indent=1), "utf-8")


def main(data: str, cache_dir: str, out: str, *numbers: str) -> None:
    target = Path(out)
    results = json.loads(target.read_text("utf-8")) if target.exists() else {}
    for number in numbers or SECTORS:
        filings = [Filing(date.fromisoformat(path.stem), None, f"{number}/{path.stem}",
                          f"{number}/{path.stem}", partial(path.read_bytes))
                   for path in sorted((Path(data) / number).glob("*.pdf"), reverse=True)]
        start = time.time()
        periods, notes = backfill(filings, cache=FileCache(Path(cache_dir)), sector=SECTORS[number],
                                  progress=lambda m, number=number: print(number, m, flush=True))
        results[number] = {"periods": periods, "notes": notes, "seconds": round(time.time() - start)}
        target.write_text(json.dumps(results, indent=1), "utf-8")
        print(number, "done in", results[number]["seconds"], "s", flush=True)


if __name__ == "__main__":
    main(*sys.argv[1:])
