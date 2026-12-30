"""Show what one engine reads on a statement page: each line, then the rows parse_sofa makes.

    uv run --extra scan python scripts/charity_bench/debug.py FILING.pdf PAGE [SIDE] [ENGINE]

PAGE is numbered from 1; SIDE is 0 or 1 for half of a sideways page, or - for the whole page.
ENGINE is tess4, tess6, rapid or quick (the page-finding read, which prints the page's text).
"""

from __future__ import annotations

import sys
from pathlib import Path

from informant.sources import scan_backfill, scan_ocr, scan_sofa


def main() -> None:
    pdf = scan_ocr.ScanPdf(Path(sys.argv[1]).read_bytes())
    number = int(sys.argv[2]) - 1
    side = None if len(sys.argv) < 4 or sys.argv[3] == "-" else int(sys.argv[3])
    engine = sys.argv[4] if len(sys.argv) > 4 else "tess4"
    img = pdf.image(number, side)
    if engine == "quick":
        import pytesseract

        pytesseract.pytesseract.tesseract_cmd = scan_ocr.tesseract_path()
        print(pytesseract.image_to_string(scan_ocr.resize_width(img, scan_ocr.QUICK_WIDTH), config="--psm 3"))
        return
    ref = number if side is None else [number, side, False]
    table, words = scan_backfill._table(pdf, ref, engine, ("charity_income",), scan_sofa.parse_sofa)
    print("size", img.size)
    for line in scan_ocr.lines_of(words):
        print(f"{line[0].yc:6.0f} " + " | ".join(f"{w.text}@{w.x0:.0f}-{w.x1:.0f}" for w in line))
    if table:
        print("columns", table.columns, "unit", table.unit)
        for r in table.rows:
            print(f"   {r.y:6.0f} {r.label!r} {r.values} {r.funds}")


if __name__ == "__main__":
    main()
