"""Run the scanned-accounts reader over downloaded filings, caching every OCR read.

    uv run --extra scan python scripts/side_by_side/run.py SAMPLE_DIR DATA_DIR OUT.json [NUMBER ...]
        [--code DIR] [--part K/N] [--workers W]

SAMPLE_DIR is claude-config/research/pdf-accounts/sample; DATA_DIR holds sample/<number>/*.pdf
(see fetch.py). Reads are cached by the picture's content in DATA_DIR/ocr-cache, so only the
first run is slow and a second run shows just what the parsing rules changed. --part 1/3 takes every
third company, so three processes can share a list (give each its own OUT.json, and about a third
of the processor's cores as --workers).
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import threading
import time
from dataclasses import asdict
from datetime import date
from functools import partial
from pathlib import Path

import pytesseract

# "--code DIR" runs a saved copy of the reader instead (to measure "before" against "after").
if "--code" in sys.argv:
    _at = sys.argv.index("--code")
    sys.path.insert(0, str(Path(sys.argv[_at + 1]).resolve()))
    del sys.argv[_at:_at + 2]

from informant.sectors import sector_of
from informant.sources import scan_backfill as back
from informant.sources import scan_ocr as ocr


def option(name: str) -> str | None:
    if name not in sys.argv:
        return None
    at = sys.argv.index(name)
    value = sys.argv[at + 1]
    del sys.argv[at:at + 2]
    return value


def key_of(img, tag: str) -> str:
    h = hashlib.sha1(img.tobytes())
    h.update(f"{img.size}{img.mode}{tag}".encode())
    return h.hexdigest()


class Disk:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        folder.mkdir(parents=True, exist_ok=True)

    def get(self, key: str, make):
        path = self.folder / f"{key}.json"
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
        value = make()
        part = self.folder / f"{key}.{threading.get_ident()}.part"
        part.write_text(json.dumps(value), encoding="utf-8")
        os.replace(part, path)
        return value


def cache_ocr(data: Path) -> None:
    """Point the reader's three OCR calls at the disk cache."""
    disk = Disk(data / "ocr-cache")
    real_words, real_rapid, real_string = ocr.tesseract_words, ocr.rapid_words, pytesseract.image_to_string

    def words(img, psm):
        got = disk.get(key_of(img, f"tess{psm}"), lambda: [asdict(w) for w in real_words(img, psm)])
        return [ocr.Word(**w) for w in got]

    def rapid(img):
        got = disk.get(key_of(img, "rapid"), lambda: [asdict(w) for w in real_rapid(img)])
        return [ocr.Word(**w) for w in got]

    pytesseract.image_to_string = lambda img, config="": disk.get(
        key_of(img, f"str{config}"), lambda: real_string(img, config=config))
    ocr.tesseract_words = back.tesseract_words = words
    ocr.rapid_words = back.rapid_words = rapid


def limit_rapid(threads: int) -> None:
    """RapidOCR takes every core, so several processes at once slow each other to a crawl."""
    import rapidocr

    real = rapidocr.RapidOCR
    rapidocr.RapidOCR = lambda params: real(
        params={**params, "EngineConfig.onnxruntime.intra_op_num_threads": threads})


class Texts:
    """Keeps what the page finder saw of each filing in DATA_DIR/texts/<number>/<made_up>.json, so
    another way of choosing pages can be tried in seconds (choices.py)."""

    def __init__(self, folder: Path) -> None:
        self.folder, self.ref = folder, ""
        self.real, ocr.choose = ocr.choose, self.choose
        self.looks: list = []

    def load(self, ref: str, path: Path, group: bool) -> bytes:
        self.ref, self.group, self.looks = ref, group, []
        return path.read_bytes()

    def choose(self, texts, sector=None, units=None, *more):
        self.looks.append(texts)
        target = self.folder / f"{self.ref}.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps({"sector": sector, "group": self.group, "units": units,
                                      "looks": self.looks}), encoding="utf-8")
        return self.real(texts, sector, units, *more)


class Memory:
    """The reader's cache interface, so we can see what each engine read."""

    def __init__(self) -> None:
        self.data: dict = {}

    def get(self, key):
        return None

    def put(self, key, value) -> None:
        self.data[key] = value


def companies(sample: Path) -> list[dict]:
    """The research sample's companies, or those in one list file (fresh.json)."""
    files = [sample] if sample.is_file() else [sample / "sample.json", sample / "holdout.json"]
    return [c for f in files for c in json.loads(f.read_text(encoding="utf-8"))["accepted"]]


def main() -> None:
    part, workers = option("--part"), option("--workers")
    sample, data, target, only = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]), set(sys.argv[4:])
    cache_ocr(data)
    if workers:
        limit_rapid(int(workers))
    seen = Texts(data / ("texts" if hasattr(back.Filing, "group") else "texts-before"))
    chosen = [c for c in companies(sample) if not only or c["number"] in only]
    if part:
        k, n = map(int, part.split("/"))
        chosen = chosen[k - 1::n]
    out, start = {}, time.time()
    for n, company in enumerate(chosen, 1):
        number = company["number"]
        memory, filings = Memory(), []
        for f in company["filings"]:
            path = data / "sample" / number / f"{f['made_up']}.pdf"
            ref = f"{number}/{f['made_up']}"
            group = "group" in f["description"].lower()
            filing = back.Filing(date.fromisoformat(f["made_up"]), f["filed"], ref, ref,
                                 partial(seen.load, ref, path, group))
            if hasattr(filing, "group"):  # not in a saved copy from before it was added
                filing.group = group
            filings.append(filing)
        periods, notes = back.backfill(filings, cache=memory, sector=sector_of(company["sic"]),
                                       workers=int(workers) if workers else None)
        out[number] = {"periods": periods, "notes": notes,
                       "filings": {k.split("#")[0]: v for k, v in memory.data.items()}}
        print(f"{n}/{len(chosen)} {number} {time.time() - start:.0f}s", flush=True)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(out, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
