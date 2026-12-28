"""Print one page of a scanned accounts PDF as the lookup reads it, to check by eye.

    uv run python -I scripts/page_text.py ACCOUNTS.pdf PAGE

PAGE counts from 1. Says whether the page was cut into columns. No model calls.
"""

import sys
from pathlib import Path

import pytesseract

from informant.sources.accounts_pdf import NATIVE_OCR_WIDTH, _ocr, _page_images, tesseract_path
from informant.sources.columns import find_columns, read_in_columns


def main() -> None:
    pytesseract.pytesseract.tesseract_cmd = tesseract_path()
    image = _page_images(Path(sys.argv[1]).read_bytes())[int(sys.argv[2]) - 1]
    if image is None:
        sys.exit("no scanned image on that page")
    pieces = []

    def ocr(piece):
        pieces.append(piece.size)
        return _ocr(piece, NATIVE_OCR_WIDTH)

    text = read_in_columns(image, ocr)
    sys.stdout.reconfigure(encoding="utf-8")
    print(text)
    print(f"--- gutter found: {find_columns(image) is not None}; pieces read: {len(pieces)}")


if __name__ == "__main__":
    main()
