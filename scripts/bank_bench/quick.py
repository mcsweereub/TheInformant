"""The page finder's quick OCR of chosen pages (1-based), to see why a page was or wasn't picked.

    uv run python scripts/bank_bench/quick.py DATA_DIR NUMBER DATE PAGE...
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytesseract

from informant.sources.accounts_pdf import tesseract_path
from informant.sources.scan_ocr import _NUMBER, QUICK_WIDTH, ScanPdf, choose, resize_width


def main(data: str, number: str, date: str, *pages: str) -> None:
    pytesseract.pytesseract.tesseract_cmd = tesseract_path()
    pdf = ScanPdf((Path(data) / number / f"{date}.pdf").read_bytes())
    for page in map(int, pages):
        text = pytesseract.image_to_string(resize_width(pdf.image(page - 1), QUICK_WIDTH), config="--psm 3")
        picked = {k: bool(v) for k, v in choose([text], None).items()}
        print(f"--- page {page}: {len(_NUMBER.findall(text))} numbers, counts as {picked}")
        print("\n".join(line for line in text.splitlines() if line.strip()))


if __name__ == "__main__":
    main(*sys.argv[1:])
