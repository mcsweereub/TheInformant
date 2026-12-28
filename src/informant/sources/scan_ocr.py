"""Page images, OCR and statement-page finding for scanned accounts.

Pages are decoded one at a time (pypdf). Dark boxes with white text get a second look.
RapidOCR is an optional second engine (`uv sync --extra scan`).
"""

from __future__ import annotations

import io
import logging
import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from PIL import Image, ImageFilter, ImageOps

from .accounts_pdf import tesseract_path

# One thread per Tesseract process; pages run in parallel instead.
os.environ.setdefault("OMP_THREAD_LIMIT", "1")

QUICK_WIDTH = 1200
RAPID_WIDTH = 1700


@dataclass
class Word:
    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    conf: float = -1.0

    @property
    def yc(self) -> float:
        return (self.y0 + self.y1) / 2


def lines_of(words: list[Word]) -> list[list[Word]]:
    """Group words into text lines by vertical overlap, left to right."""
    lines: list[list[Word]] = []
    for w in sorted(words, key=lambda w: w.yc):
        h = max(1.0, w.y1 - w.y0)
        if lines:
            last = lines[-1]
            ly = sum(x.yc for x in last) / len(last)
            lh = sum(x.y1 - x.y0 for x in last) / len(last)
            if abs(w.yc - ly) < 0.5 * max(h, lh):
                last.append(w)
                continue
        lines.append([w])
    return [sorted(line, key=lambda w: w.x0) for line in lines]


class ScanPdf:
    """A filed PDF. Pages are decoded on demand: a 300 dpi page is about 9 MB in memory, so
    holding a 200-page report (times ten filings) would not fit a 16 GB laptop comfortably."""

    def __init__(self, data: bytes) -> None:
        from pypdf import PdfReader

        logging.getLogger("pypdf").setLevel(logging.ERROR)  # xref warnings are noise here
        self._reader = PdfReader(io.BytesIO(data))
        self._lock = threading.Lock()  # pypdf readers are not thread-safe

    def __len__(self) -> int:
        return len(self._reader.pages)

    def image(self, number: int) -> Image.Image | None:
        """The page's scan as filed, upright, greyscale. `number` is 0-based."""
        try:
            with self._lock:
                page = self._reader.pages[number]
                img = page.images[0].image.convert("L")
                rotation = page.rotation
        except Exception:  # no image, or a damaged one
            return None
        return img.rotate(-rotation, expand=True) if rotation else img


def resize_width(img: Image.Image, width: int) -> Image.Image:
    if img.width <= width:
        return img
    return img.resize((width, max(1, round(img.height * width / img.width))), Image.LANCZOS)


# --- white text on black boxes --------------------------------------------------------------
# Tesseract 4+ expects dark text on a light background (tessdoc, "Improving the quality of the
# output"), so shaded/black table headers are lost. Find the dark areas, flip them, re-read.


def dark_mask(img: Image.Image) -> Image.Image | None:
    """255 where the neighbourhood is mostly black (a filled box), else 0. None if no such area."""
    radius = max(6, img.width // 150)
    black = img.point(lambda p: 255 if p < 128 else 0)
    mask = black.filter(ImageFilter.BoxBlur(radius)).point(lambda p: 255 if p > 140 else 0)
    share = mask.histogram()[255] / (img.width * img.height)
    return mask if share > 0.001 else None


def tesseract_words(img: Image.Image, psm: int) -> list[Word]:
    import pytesseract

    pytesseract.pytesseract.tesseract_cmd = tesseract_path()
    d = pytesseract.image_to_data(img, config=f"--psm {psm}", output_type=pytesseract.Output.DICT)
    out = []
    for i, t in enumerate(d["text"]):
        t = (t or "").strip()
        if t:
            out.append(Word(t, d["left"][i], d["top"][i], d["left"][i] + d["width"][i],
                            d["top"][i] + d["height"][i], float(d["conf"][i])))
    return out


def words_with_inverted_boxes(img: Image.Image, psm: int) -> list[Word] | None:
    """A normal read, with the words inside dark boxes replaced by a read of the flipped box.
    None when the page has no dark box (so there is nothing new to try)."""
    mask = dark_mask(img)
    if mask is None:
        return None
    flipped = Image.composite(ImageOps.invert(img), img, mask)

    def inside(w: Word) -> bool:
        x = min(img.width - 1, int((w.x0 + w.x1) / 2))
        y = min(img.height - 1, int(w.yc))
        return mask.getpixel((x, y)) > 0

    return ([w for w in tesseract_words(img, psm) if not inside(w)]
            + [w for w in tesseract_words(flipped, psm) if inside(w)])


# --- RapidOCR (optional second engine) --------------------------------------------------------

_rapid = None


def rapid_available() -> bool:
    try:
        import onnxruntime  # noqa: F401
        import rapidocr  # noqa: F401
    except ImportError:
        return False
    return True


def rapid_words(img: Image.Image) -> list[Word]:
    """RapidOCR returns text lines; spread each line's box across its words. Boxes come back in
    the coordinates of the image passed in (already resized by the caller)."""
    global _rapid
    import numpy as np

    if _rapid is None:
        from rapidocr import RapidOCR

        _rapid = RapidOCR(params={"Global.log_level": "error"})
    result = _rapid(np.array(img.convert("RGB")))
    if result.boxes is None:
        return []
    out: list[Word] = []
    for box, text, score in zip(result.boxes, result.txts, result.scores, strict=True):
        xs, ys = [float(p[0]) for p in box], [float(p[1]) for p in box]
        x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
        n = max(1, len(text))
        for m in re.finditer(r"\S+", text):
            out.append(Word(m.group(0), x0 + (x1 - x0) * m.start() / n, y0,
                            x0 + (x1 - x0) * m.end() / n, y1, float(score) * 100))
    return out


# --- finding the statement pages --------------------------------------------------------------

_NUMBER = re.compile(r"\(?\d{1,3}(?:[,.]\d{3})+\)?|\(?\d{3,}\)?")
TOPICS = {
    "pl": re.compile(r"(income statement|profit and loss|statement of (\w+ )?(comprehensive income|profit or loss"
                     r"|income))", re.I),
    # "posi": a large heading can lose its last letters to OCR (measured: Monzo 2024).
    "bs": re.compile(r"(balance sheet|statement of financial posi)", re.I),
    "cf": re.compile(r"(cash ?flow statement|statement of cash ?flows)", re.I),
}
MUST = {
    "pl": re.compile(r"(turnover|revenue|sales|total income|interest income).*\n(.*\n)*.*before (income )?tax", re.I),
    "bs": re.compile(r"net (\(?liabilities\)?/)?assets|net \(?liabilities|total equity"
                     r"|shareholders['’]? (funds|deficit)", re.I),
    "cf": re.compile(r"cash (and cash equivalents|at bank)", re.I),
}
_GROUP = re.compile(r"consolidated|group", re.I)
# A bank's or insurer's profit and loss account needn't say turnover or revenue.
SECTOR_PL = {
    "bank": re.compile(r"(total (operating )?income|interest (income|receivable))[\s\S]*before (income )?tax", re.I),
    "insurer": re.compile(r"(insurance revenue|premiums)[\s\S]*before (income )?tax", re.I),
}


def restatement_note(heading_line: str, text: str) -> bool:
    """A note explaining a restatement ("impacted lines", "as reported | adjustment |
    restated") looks like the statement itself but holds only some of its rows."""
    return "impacted" in heading_line.lower() or bool(
        re.search(r"as (previously )?(reported|stated)", text, re.I) and re.search(r"adjustment", text, re.I))


def heading(text: str, pattern: re.Pattern[str]) -> str | None:
    top = [line.strip(" .,:;'‘’\"*|") for line in text.splitlines() if line.strip()][:8]
    for line in top + [f"{a} {b}" for a, b in zip(top, top[1:], strict=False)]:  # wrapped headings
        line = re.sub(r"(?<=[A-Za-z])[.,](?=[A-Za-z])", " ", line)  # a speck: "Statement of.Profit"
        line = re.sub(r"\s*(for the (financial )?(year|period|\d+ weeks|52|53).*|as at .*|at \d.*)$", "",
                      line, flags=re.I)
        m = pattern.search(line)
        if m and (len(line) < len(m.group(0)) + 45 or m.start() <= 20):
            return line
    return None


def choose(texts: list[str], sector: str | None = None) -> dict[str, list[int]]:
    """For each statement, up to three candidate pages (0-based), best first."""
    chosen: dict[str, list[int]] = {}
    must = {**MUST, "pl": SECTOR_PL.get(sector, MUST["pl"])}
    for topic, pattern in TOPICS.items():
        scored = []
        for i, t in enumerate(texts):
            h = heading(t, pattern)
            if not h or re.search(r"notes? to|contents|continued", h, re.I):
                continue
            figures = len(_NUMBER.findall(t))
            if figures < 12:
                continue
            scored.append((not restatement_note(h, t), 1 if must[topic].search(t) else 0,
                           2 if _GROUP.search(h) else 1, figures, i))
        scored.sort(reverse=True)
        chosen[topic] = [i for *_, i in scored[:3]]
    return chosen


def find_pages(pdf: ScanPdf, workers: int, sector: str | None = None) -> dict[str, list[int]]:
    """A quick read of every page. Note the measured code uses Tesseract's default page
    segmentation (psm 3) here, not psm 6."""
    import pytesseract

    pytesseract.pytesseract.tesseract_cmd = tesseract_path()

    def quick(number: int, invert: bool = False) -> str:
        img = pdf.image(number)
        if img is None:
            return ""
        img = resize_width(img, QUICK_WIDTH)
        if invert:
            mask = dark_mask(img)
            if mask is None:
                return ""
            img = Image.composite(ImageOps.invert(img), img, mask)
        try:
            return pytesseract.image_to_string(img, config="--psm 3")
        except Exception:
            return ""

    with ThreadPoolExecutor(max_workers=workers) as pool:
        texts = list(pool.map(quick, range(len(pdf))))
        chosen = choose(texts, sector)
        if not chosen["pl"] or not chosen["bs"]:  # white-on-black headings? look again
            again = list(pool.map(lambda n: quick(n, invert=True), range(len(pdf))))
            second = choose([b or a for a, b in zip(texts, again, strict=True)], sector)
            chosen = {k: chosen[k] or second[k] for k in chosen}
    return chosen
