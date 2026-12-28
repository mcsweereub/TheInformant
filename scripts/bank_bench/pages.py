"""Page images of the downloaded scans, for reading the answer key by eye.

    uv run python scripts/bank_bench/pages.py info DATA_DIR
    uv run python scripts/bank_bench/pages.py sheet DATA_DIR NUMBER DATE FIRST LAST OUT_DIR
    uv run python scripts/bank_bench/pages.py page DATA_DIR NUMBER DATE OUT_DIR PAGE...

Page numbers are 1-based. "sheet" makes contact sheets of 12 small pages; "page" saves
single pages large enough to read.
"""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw

from informant.sources.accounts_pdf import has_text_layer, pdf_page_texts
from informant.sources.scan_ocr import ScanPdf, resize_width


def load(data: str, number: str, date: str) -> ScanPdf:
    return ScanPdf((Path(data) / number / f"{date}.pdf").read_bytes())


def info(data: str) -> None:
    for path in sorted(Path(data).glob("*/*.pdf")):
        raw = path.read_bytes()
        pdf = ScanPdf(raw)
        first = pdf.image(0)
        print(path.parent.name, path.stem, len(pdf), "pages", first.size if first else None,
              "text layer" if has_text_layer(pdf_page_texts(raw)) else "scan")


def sheet(data: str, number: str, date: str, first: str, last: str, out: str) -> None:
    pdf = load(data, number, date)
    Path(out).mkdir(parents=True, exist_ok=True)
    pages = list(range(int(first), min(int(last), len(pdf)) + 1))
    for start in range(0, len(pages), 12):
        canvas = Image.new("L", (1600, 1740), 128)
        for k, n in enumerate(pages[start:start + 12]):
            img = pdf.image(n - 1)
            if img is None:
                continue
            img = img.copy()
            img.thumbnail((396, 576))
            x, y = (k % 4) * 400, (k // 4) * 580
            canvas.paste(img, (x, y))
            draw = ImageDraw.Draw(canvas)
            draw.rectangle((x, y, x + 44, y + 16), fill=0)
            draw.text((x + 4, y + 3), str(n), fill=255)
        target = Path(out) / f"{number}-{date}-sheet-{pages[start]:03d}.png"
        canvas.save(target)
        print(target)


def page(data: str, number: str, date: str, out: str, *numbers: str) -> None:
    pdf = load(data, number, date)
    Path(out).mkdir(parents=True, exist_ok=True)
    for n in map(int, numbers):
        img = pdf.image(n - 1)
        if img is None:
            print(n, "no image")
            continue
        target = Path(out) / f"{number}-{date}-p{n:03d}.png"
        resize_width(img, 1300).save(target)
        print(target)


if __name__ == "__main__":
    {"info": info, "sheet": sheet, "page": page}[sys.argv[1]](*sys.argv[2:])
