"""Replay the unit rules on the words read.py saved, and list filings whose statements'
units differ.

    uv run python -I -B scripts/unit_check/replay.py OUT_DIR [--all]

Each engine's reading of each filing is taken on its own, as read_filing does (except that an
insurer's two account pages aren't joined). --all lists every reading, not only the differing.
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

from informant.sources.scan_backfill import WANTED
from informant.sources.scan_ocr import Word
from informant.sources.scan_table import figures_from, parse_table, pick


def tables_of(filing: dict, engine: str) -> tuple[dict, dict]:
    tables, pages = {}, {}
    for read in filing["reads"]:
        statement = read["statement"]
        if read["engine"] != engine or (statement in pages and pages[statement][1]):
            continue
        table = parse_table([Word(*w) for w in read["words"]], read["width"], read["height"])
        if table is None:
            continue
        wanted = WANTED[filing["sector"]][statement]
        good = not wanted or any(pick(table, f) for f in wanted)
        if statement not in tables or good:
            tables[statement], pages[statement] = table, (read["ref"], good)
    return tables, pages


def main(out: str, *flags: str) -> None:
    counts: Counter = Counter()
    for path in sorted((Path(out) / "words").glob("*.json")):
        filing = json.loads(path.read_text("utf-8"))
        for engine in ("tess4", "tess6"):
            tables, pages = tables_of(filing, engine)
            raw = {s: (t.unit, t.unit_stated) for s, t in tables.items()}
            figures = figures_from(tables)
            counts["readings"] += 1
            counts["figures"] += len(figures)
            known = {unit for unit, _ in raw.values() if unit}
            compared = [s for s, (unit, _) in raw.items() if unit]
            counts["compared"] += len(compared) > 1
            for _, stated in raw.values():
                counts[f"table stated={stated}"] += 1
            if len(known) > 1:
                doubted = sorted(f"{n}/{y}" for (n, y), f in figures.items() if f.unit_doubt)
                counts["differ"] += 1
                counts["differ, something doubted"] += bool(doubted)
                counts["figures doubted"] += len(doubted)
            if len(known) > 1 or "--all" in flags:
                shown = ", ".join(f"{s} {u}{'' if st else ' (unstated)'} p{_page(pages[s][0])}"
                                  for s, (u, st) in raw.items())
                print(path.stem, engine, shown)
    print(dict(counts))


def _page(ref) -> str:
    return str(ref + 1) if isinstance(ref, int) else f"{ref[0] + 1}{'LR'[ref[1]]}"


if __name__ == "__main__":
    main(*sys.argv[1:])
