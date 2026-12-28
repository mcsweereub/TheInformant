"""Try narrative_pages on scanned filings and leave what's needed to check it by eye.

    uv run python -I scripts/narrative_test.py DATA_DIR OUT_DIR [--sheets] [--resharp]

DATA_DIR holds <company number>/<made-up date>.pdf (claude-config's pdf-accounts/bench/fetch.py).
For each filing OUT_DIR gets <number>.json (per-page quick text, chosen pages, their full-resolution
text, seconds) and, with --sheets, contact sheets of every page. Quick text is reused on a second run,
along with its timing, so the page rule can be changed and re-run in seconds.
"""

import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytesseract
from PIL import Image, ImageDraw

from informant.sources.accounts_pdf import (
    QUICK_OCR_WIDTH,
    _ocr,
    _page_images,
    narrative_pages,
    pdf_page_texts,
    tesseract_path,
)

NATIVE = 100_000  # wider than any scan: no shrinking


def sheets(images, chosen: set[int], stem: Path) -> None:
    cols, rows, w, h = 6, 4, 330, 466
    for s in range(0, len(images), cols * rows):
        sheet = Image.new("L", (cols * w, rows * h), 255)
        draw = ImageDraw.Draw(sheet)
        for k, image in enumerate(images[s:s + cols * rows]):
            x, y = (k % cols) * w, (k // cols) * h
            if image is not None:
                thumb = image.convert("L")
                thumb.thumbnail((w - 6, h - 22))
                sheet.paste(thumb, (x + 3, y + 20))
            page = s + k + 1
            draw.rectangle([x, y, x + w - 1, y + h - 1], outline=0, width=4 if page in chosen else 1)
            draw.text((x + 6, y + 4), f"p{page}" + ("  CHOSEN" if page in chosen else ""), fill=0, font_size=15)
        sheet.save(f"{stem}-sheet{s // (cols * rows) + 1:02d}.png")


def main() -> None:
    data, out = Path(sys.argv[1]), Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    pytesseract.pytesseract.tesseract_cmd = tesseract_path()
    workers = max(2, (os.cpu_count() or 4) - 1)
    for pdf in sorted(data.glob("*/*.pdf")):
        number = pdf.parent.name
        record_path = out / f"{number}.json"
        old = json.loads(record_path.read_text("utf-8")) if record_path.exists() else {}
        content = pdf.read_bytes()
        images = None
        if "quick" not in old:
            t = time.perf_counter()
            images = _page_images(content)
            with ThreadPoolExecutor(workers) as pool:
                old["quick"] = list(pool.map(lambda im: _ocr(im, QUICK_OCR_WIDTH), images))
            old["quick_seconds"] = round(time.perf_counter() - t, 1)
            old["text_layer_chars"] = sum(len(x.strip()) for x in pdf_page_texts(content))
        pages, notes = narrative_pages(old["quick"])
        sharp = {} if "--resharp" in sys.argv else old.get("sharp", {})
        todo = [p.number for p in pages if str(p.number) not in sharp]
        if todo:
            images = images or _page_images(content)
            t = time.perf_counter()
            with ThreadPoolExecutor(workers) as pool:
                texts = list(pool.map(lambda n, scans=images: _ocr(scans[n - 1], NATIVE), todo))
            old["sharp_seconds"] = round(time.perf_counter() - t, 1)
            old.pop("sharp_page_seconds", None)
            sharp.update({str(n): x for n, x in zip(todo, texts, strict=True)})
        old.update(sharp=sharp, made_up=pdf.stem, total=len(old["quick"]), notes=notes,
                   chosen={str(p.number): p.topics for p in pages})
        record_path.write_text(json.dumps(old), "utf-8")
        if "--sheets" in sys.argv:
            images = images or _page_images(content)
            sheets(images, {p.number for p in pages}, out / number)
        nums = [p.number for p in pages if "narrative" in p.topics]
        print(number, pdf.stem, f"total={old['total']} narrative={nums[:1]}..{nums[-1:]} ({len(nums)})",
              "note=", [p.number for p in pages if "turnover_note" in p.topics],
              f"quick={old['quick_seconds']}s sharp={old.get('sharp_seconds')}s",
              "width=", None if images is None or images[0] is None else images[0].width, notes, flush=True)


if __name__ == "__main__":
    main()
