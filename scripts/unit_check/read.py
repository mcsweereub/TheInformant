"""OCR the statement pages of the downloaded scans and keep the words, so that the unit
rules can be replayed (replay.py) without reading again.

    uv run python -I -B scripts/unit_check/read.py SAMPLE_DIR OUT_DIR [PART OF]

PART OF (e.g. 0 2) takes every second company, to run two at once.
"""

from __future__ import annotations

import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import astuple
from pathlib import Path

from informant.sectors import sector_of
from informant.sources.scan_backfill import WANTED, _table
from informant.sources.scan_ocr import ScanPdf, find_pages


def main(sample: str, out: str, part: str = "0", of: str = "1") -> None:
    companies = [c for name in ("sample.json", "holdout.json")
                 for c in json.loads((Path(sample) / name).read_text())["accepted"]]
    words_dir = Path(out) / "words"
    words_dir.mkdir(parents=True, exist_ok=True)
    workers = max(2, ((os.cpu_count() or 4) - 1) // int(of))
    for company in companies[int(part)::int(of)]:
        number, sector = company["number"], sector_of(company["sic"])
        for path in sorted((Path(out) / "scans" / number).glob("*.pdf"), reverse=True):
            target = words_dir / f"{number}_{path.stem}.json"
            if target.exists():
                continue
            start = time.time()
            try:
                pdf = ScanPdf(path.read_bytes())
                pages = find_pages(pdf, workers, sector)
                jobs = [(s, ref, engine) for s in ("pl", "bs", "cf") for ref in pages.get(s, [])[:2]
                        for engine in ("tess4", "tess6")]

                def run(job, pdf=pdf, sector=sector):
                    statement, ref, engine = job
                    img = pdf.image(ref) if isinstance(ref, int) else pdf.image(ref[0], ref[1])
                    if img is None:
                        return None
                    words = _table(pdf, ref, engine, WANTED[sector][statement])[1]
                    return {"statement": statement, "ref": ref, "engine": engine, "width": img.width,
                            "height": img.height, "words": [astuple(w) for w in words]}

                with ThreadPoolExecutor(max_workers=workers) as pool:
                    reads = [r for r in pool.map(run, jobs) if r]
                target.write_text(json.dumps({"sector": sector, "reads": reads}), "utf-8")
                print(number, path.stem, len(pdf), "pages", round(time.time() - start), "s", flush=True)
            except Exception as e:
                print(number, path.stem, "failed:", e, flush=True)


if __name__ == "__main__":
    main(*sys.argv[1:])
