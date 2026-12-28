"""Which filings hold two pages side by side on one sideways page?

    uv run python scripts/side_by_side/layouts.py DATA_DIR

Lists, per filing, the pages with a blank middle margin (scan_spread.gutter) and how many of
those the OCR reads as two pages of their own (scan_spread.own_page on each half).
"""

import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytesseract
from run import cache_ocr

from informant.sources import scan_ocr as ocr
from informant.sources.accounts_pdf import tesseract_path
from informant.sources.scan_spread import gutter, own_page


def main() -> None:
    data = Path(sys.argv[1])
    cache_ocr(data)
    pytesseract.pytesseract.tesseract_cmd = tesseract_path()
    total = wide_total = 0
    for path in sorted((data / "sample").glob("*/*.pdf")):
        pdf = ocr.ScanPdf(path.read_bytes())
        wide, two = [], []

        def look(number: int, pdf=pdf):
            img = pdf.image(number)
            if img is None or (cut := gutter(img)) is None:
                return None
            halves = (img.crop((0, 0, cut, img.height)), img.crop((cut, 0, img.width, img.height)))
            texts = [pytesseract.image_to_string(ocr.resize_width(h, ocr.QUICK_WIDTH), config="--psm 3")
                     for h in halves]
            return all(map(own_page, texts))

        with ThreadPoolExecutor(max_workers=8) as pool:
            for number, got in enumerate(pool.map(look, range(len(pdf)))):
                if got is not None:
                    wide.append(number + 1)
                    if got:
                        two.append(number + 1)
        total += 1
        if wide:
            wide_total += 1
            print(f"{path.parent.name}/{path.stem}: {len(pdf)} pages; blank middle on {wide}; two pages {two}",
                  flush=True)
    print(total, "filings;", wide_total, "with a blank middle margin on some page")


if __name__ == "__main__":
    main()
