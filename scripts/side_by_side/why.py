"""Why was a page chosen? Prints every page that could be a statement, as the page finder saw it.

    uv run --extra scan python scripts/side_by_side/why.py DATA_DIR NUMBER/MADE_UP [...] [--text PAGE]

One line per candidate: page (from 1; L or R for half a page), its statement and heading, whose it is said to be ("group",
"company" or "-"), balance sheet rows found (of 8), equity total or not, how many figures. Then the
choice. --text prints what the quick OCR read on one page. Uses run.py's OCR cache.
"""

import sys
from pathlib import Path

from run import cache_ocr, option

from informant.sources import scan_group as grp
from informant.sources import scan_ocr as ocr


def texts_of(data: Path, ref: str, group: bool = True) -> tuple[dict, dict, dict]:
    """Every page's quick read, {"12" or "12L": text}, first and (if made) with dark boxes flipped, and the choice."""
    seen, real = [], ocr.choose

    def spy(texts, sector=None, units=None, group=False):
        seen.append((texts, units))
        return real(texts, sector, units, group)

    ocr.choose = spy
    try:
        chosen = ocr.find_pages(ocr.ScanPdf((data / "sample" / f"{ref}.pdf").read_bytes()), 6, None, group)
    finally:
        ocr.choose = real
    texts, units = seen[0]
    names = [f"{n + 1}{'' if side is None else 'LR'[side]}" for n, side in units]
    return dict(zip(names, texts, strict=True)), dict(zip(names, seen[1][0], strict=True)) if len(seen) > 1 else {}, chosen


def main() -> None:
    page = option("--text")
    data = Path(sys.argv[1])
    cache_ocr(data)
    for ref in sys.argv[2:]:
        first, second, chosen = texts_of(data, ref)
        print("==", ref, chosen)
        if page:
            for texts in (first, second):
                print(texts[page] if texts else "(no second look)", "\n-----")
            continue
        for name, text in (second or first).items():
            rows = sum(any(r.search(x) for x in text.splitlines()) for r in grp._SHEET_ROWS)
            for topic, pattern in ocr.TOPICS.items():
                h = ocr.heading(text, pattern)
                if (h or topic == "bs" and rows >= 5) and len(ocr._NUMBER.findall(text)) >= 12:
                    print(f"{name:>4} {topic:4} {grp.page_owner(h or '', text) or '-':8} rows {rows}",
                          "equity" if ocr.MUST[topic].search(text) else "      ",
                          len(ocr._NUMBER.findall(text)), "|", h)


if __name__ == "__main__":
    main()
