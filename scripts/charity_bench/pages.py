"""Save pages of a scanned filing as images, to read them by eye.

    uv run python scripts/charity_bench/pages.py FILING.pdf OUT_DIR PAGE [PAGE ...]

Pages are numbered from 1.
"""

from __future__ import annotations

import sys
from pathlib import Path

from informant.sources.scan_ocr import ScanPdf, resize_width


def main() -> None:
    source, out = Path(sys.argv[1]), Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    pdf = ScanPdf(source.read_bytes())
    for number in map(int, sys.argv[3:]):
        img = pdf.image(number - 1)
        if img is None:
            print("no image on page", number)
            continue
        resize_width(img, 1400).save(out / f"{source.stem}-p{number}.png")


if __name__ == "__main__":
    main()
