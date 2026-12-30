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
from .scan_spread import gutter, own_page, owner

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

    def image(self, number: int, side: int | None = None) -> Image.Image | None:
        """The page's scan as filed, upright, greyscale. `number` is 0-based. `side` 0 or 1
        is the left or right half of a page that holds two side by side."""
        try:
            with self._lock:
                page = self._reader.pages[number]
                img = page.images[0].image.convert("L")
                rotation = page.rotation
        except Exception:  # no image, or a damaged one
            return None
        img = img.rotate(-rotation, expand=True) if rotation else img
        if side is None:
            return img
        cut = gutter(img)
        if cut is None:
            return None
        return img.crop((0, 0, cut, img.height) if side == 0 else (cut, 0, img.width, img.height))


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


def release_rapid() -> None:
    """Drop the RapidOCR engine; the next read loads it again (under 2 s). For long-running
    programs: it gave back about 50 MB (scripts/rapid_memory.py). The imported libraries stay."""
    global _rapid
    _rapid = None


def rapid_words(img: Image.Image) -> list[Word]:
    """RapidOCR returns text lines; spread each line's box across its words. Boxes come back in
    the coordinates of the image passed in (already resized by the caller)."""
    global _rapid
    import numpy as np

    engine = _rapid  # held here so release_rapid() in another thread can't pull it away
    if engine is None:
        from rapidocr import RapidOCR

        engine = _rapid = RapidOCR(params={"Global.log_level": "error"})
    result = engine(np.array(img.convert("RGB")))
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
    # A charity's. "activit": as above, a large heading can lose its last letters.
    "sofa": re.compile(r"statement of (the )?financial ?activit", re.I),
}
MUST = {
    "pl": re.compile(r"(turnover|revenue|sales|total income|interest income).*\n(.*\n)*.*before (income )?tax", re.I),
    "bs": re.compile(r"net (\(?liabilities\)?/)?assets|net \(?liabilities|total equity"
                     r"|shareholders['’]? (funds|deficit)", re.I),
    "cf": re.compile(r"cash (and cash equivalents|at bank)", re.I),
    "sofa": re.compile(r"total (income|incoming)", re.I),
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


# "Consolidated and company balance sheets  <name of company> annual report 2026": the running
# header shares the line, so it is long, but nothing before the statement's name makes it prose.
_QUALIFIERS = re.compile(r"((consolidated|group|company|parent|and|&)\s+)+", re.I)


def heading(text: str, pattern: re.Pattern[str]) -> str | None:
    top = [line.strip(" .,:;'‘’\"*|") for line in text.splitlines() if line.strip()][:8]
    for line in top + [f"{a} {b}" for a, b in zip(top, top[1:], strict=False)]:  # wrapped headings
        line = re.sub(r"(?<=[A-Za-z])[.,](?=[A-Za-z])", " ", line)  # a speck: "Statement of.Profit"
        line = re.sub(r"\s*(for the (financial )?(year|period|\d+ weeks|52|53).*|as at .*|at \d.*)$", "",
                      line, flags=re.I)
        m = pattern.search(line)
        if m and (len(line) < len(m.group(0)) + 45 or m.start() <= 20
                  or _QUALIFIERS.fullmatch(line[:m.start()])):
            return line
    return None


# Headed as the charity's or parent's own statement. Narrower than scan_spread.owner: a charity
# is often called a Trust, Society or Association, and so is its group statement.
_OWN_SOFA = re.compile(r"\b(charity|company|parent)(['’]s)?\s+statement\b"
                       r"|activit\w*\W+(for\s+)?(the\s+)?(charity|company|parent)\b", re.I)


# A page to read: its 0-based number, or [number, side, unsure] for half of a sideways page.
# (Lists, not tuples, so a cached reading comes back the same from JSON.)
PageRef = int | list


def choose(texts: list[str], sector: str | None = None,
           units: list[tuple[int, int | None]] | None = None) -> dict[str, list[PageRef]]:
    """For each statement, up to three candidate pages, best first. `units` says what each text
    is: (page number, None) for a whole page, (page number, 0 or 1) for one half of it.

    A half headed as the company's or charity's is never taken in group accounts. Where both
    halves hold the same statement and neither heading says whose it is, both are unsure."""
    units = units or [(i, None) for i in range(len(texts))]
    chosen: dict[str, list[PageRef]] = {}
    must = {**MUST, "pl": SECTOR_PL.get(sector, MUST["pl"])}
    headings = {topic: [heading(t, pattern) for t in texts] for topic, pattern in TOPICS.items()}
    group_accounts = any(h and owner(h) == "group" for found in headings.values() for h in found)
    charity = False
    for topic in TOPICS:
        found = headings[topic]
        scored = []
        for i, t in enumerate(texts):
            h = found[i]
            if not h or re.search(r"notes? to|contents|continued", h, re.I):
                continue
            number, side = units[i]
            # Last year's statement printed on its own would be taken for this year's.
            if topic == "sofa" and re.search(r"comparative|prior (year|period)", h, re.I):
                continue
            whose = beside = None
            if topic == "sofa":
                charity = charity or len(_NUMBER.findall(t)) >= 12
                # In group accounts only the consolidated statement, even on a whole page.
                if group_accounts and owner(h) != "group" and _OWN_SOFA.search(h):
                    continue
            if side is not None:
                whose = owner(h)
                # the other half's heading, if it holds the same statement
                beside = next((found[j] for j, u in enumerate(units) if u == (number, 1 - side)), None)
                # Never the company's in group accounts, nor the plain half next to the group's.
                if (topic != "sofa" and whose == "company" and group_accounts) or (whose is None and beside and owner(beside) == "group"):
                    continue
            figures = len(_NUMBER.findall(t))
            if figures < 12:
                continue
            ref: PageRef = number
            if side is not None:
                ref = [number, side, whose is None and beside is not None and owner(beside) is None]
            fits = 2 if must[topic].search(t) else 0
            # A bank's or insurer's statutory balance sheet may print no equity total. It still
            # comes after a page that does: a summary of several years often leaves it out.
            if not fits and sector and topic == "bs" and re.search("total liabilities", t, re.I):
                fits = 1
            scored.append((not restatement_note(h, t), fits,
                           2 if _GROUP.search(h) else 1, figures, i, ref))
        scored.sort(key=lambda s: s[:5], reverse=True)
        if topic == "sofa" and group_accounts:
            if any(s[2] == 2 for s in scored):
                scored = [s for s in scored if s[2] == 2]
            elif len(scored) > 1:  # two statements, neither saying it is the group's
                scored = [(*s[:-1], [s[-1], None, True] if isinstance(s[-1], int) else s[-1])
                          for s in scored]
        chosen[topic] = [s[-1] for s in scored[:3]]
    # A charity has no profit and loss account to read, even if its statement can't be used: a
    # summary elsewhere would put its income under "turnover".
    if charity and not sector:
        chosen["pl"] = []
    return chosen


def find_pages(pdf: ScanPdf, workers: int, sector: str | None = None) -> dict[str, list[PageRef]]:
    """A quick read of every page. Note the measured code uses Tesseract's default page
    segmentation (psm 3) here, not psm 6."""
    import pytesseract

    pytesseract.pytesseract.tesseract_cmd = tesseract_path()

    def read(img: Image.Image, invert: bool) -> str:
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

    def quick(number: int) -> list[tuple[int | None, str]]:
        """[(None, the page's text)], or one entry per half for two pages side by side."""
        img = pdf.image(number)
        if img is None:
            return [(None, "")]
        cut = gutter(img)
        if cut is not None:
            halves = [read(img.crop((0, 0, cut, img.height)), False),
                      read(img.crop((cut, 0, img.width, img.height)), False)]
            if all(own_page(t) for t in halves):
                return list(enumerate(halves))
        return [(None, read(img, False))]

    def inverted(unit: tuple[int, int | None]) -> str:
        img = pdf.image(*unit)
        return "" if img is None else read(img, True)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        units, texts = [], []
        for number, parts in enumerate(pool.map(quick, range(len(pdf)))):
            for side, text in parts:
                units.append((number, side))
                texts.append(text)
        chosen = choose(texts, sector, units)
        if not chosen["pl"] or not chosen["bs"]:  # white-on-black headings? look again
            again = list(pool.map(inverted, units))
            second = choose([b or a for a, b in zip(texts, again, strict=True)], sector, units)
            chosen = {k: chosen[k] or second[k] for k in chosen}
    return chosen
