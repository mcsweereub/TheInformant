"""Read a scanned page column by column.

Tesseract sometimes reads straight across two columns, which breaks sentences apart, and a quote
from the page then fails the check in llm/reasons.py. So a page with a clear vertical gutter is
cut up and read in order: anything full-width above, the left column, the right column, then
anything below. A table has gutters too, so the cut is only kept when both sides read as prose,
or one does and the other is a picture.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from statistics import median

WORK_WIDTH = 800  # pixels: the gutter is looked for on a shrunk copy of the page
INK = 150  # grey levels below this are ink
MARGIN = 0.03  # of the width at each side ignored: scans often have dark edges
GUTTER = 10  # pixels of WORK_WIDTH: wider than the space between two words
SEARCH = (0.3, 0.7)  # where across the page a gutter may start
NOISE_ROWS = 2  # ink in the gutter this shallow is a speck or a ruled line
MIN_COLUMN_INK = 0.08  # of the page height: rows with ink that each side must have
MAX_DEPTH = 2  # splits inside splits: three columns, or columns below a full-width block
PADDING = 20  # white border round each piece, which Tesseract reads better with

Box = tuple[int, int, int, int]


def find_columns(image) -> tuple[Box | None, Box, Box, Box | None] | None:
    """(above, left, right, below) boxes of the tallest pair of columns on the page, or None."""
    width = WORK_WIDTH
    height = max(1, round(image.height * width / image.width))
    ink = image.convert("L").resize((width, height)).point(lambda p: 1 if p < INK else 0).tobytes()
    lo, hi = int(width * MARGIN), int(width * (1 - MARGIN))
    rows = [ink[y * width + lo:y * width + hi] for y in range(height)]
    first = [lo + row.find(1) if 1 in row else width for row in rows]
    last = [lo + row.rfind(1) for row in rows]  # below lo when the row is blank

    best: list[tuple[int, int, int, int]] = []  # (score, x, top, bottom), all with the top score
    for x in range(int(width * SEARCH[0]), int(width * SEARCH[1])):
        crossed = [1 in row[x - lo:x - lo + GUTTER] for row in rows]
        top = left = right = run = 0
        for y in range(height + 1):
            run = run + 1 if y < height and crossed[y] else 0
            if y == height or run == NOISE_ROWS + 1:
                bottom = y - NOISE_ROWS if run else height
                score = min(left, right)
                if score and (not best or score >= best[0][0]):
                    if best and score > best[0][0]:
                        best = []
                    best.append((score, x, top, bottom))
                left = right = 0
            if y < height:
                if crossed[y] and run > NOISE_ROWS:
                    top = y + 1
                elif not crossed[y]:
                    left += first[y] < x
                    right += last[y] >= x + GUTTER
    if not best or best[0][0] < MIN_COLUMN_INK * height:
        return None
    _, x, top, bottom = best[len(best) // 2]  # the middle of the gutter

    # Cut between lines: move off the full-width line to the nearest row with no ink at all.
    if top > 0:
        top = next((y for y in range(top, bottom) if first[y] == width), top)
    if bottom < height:
        bottom = next((y for y in range(bottom - 1, top, -1) if first[y] == width), bottom)

    scale = image.width / width
    cut = round((x + GUTTER / 2) * scale)
    y0, y1 = round(top * scale), image.height if bottom == height else round(bottom * scale)

    def band(a: int, b: int, box: Box) -> Box | None:
        return box if any(first[y] < width for y in range(a, b)) else None

    return (band(0, top, (0, 0, image.width, y0)), (0, y0, cut, y1), (cut, y0, image.width, y1),
            band(bottom, height, (0, y1, image.width, image.height)))


def is_prose(text: str) -> bool:
    """Running text, not the labels or the figures of a table."""
    lines = [line.split() for line in text.splitlines()]
    words = [n for line in lines if (n := sum(1 for t in line if re.search(r"[^\W\d_]", t)))]
    tokens = [t for line in lines for t in line]
    numbers = sum(1 for t in tokens if re.search(r"\d", t) and not re.search(r"[^\W\d_]", t))
    return len(words) >= 4 and median(words) >= 4 and numbers < 0.2 * len(tokens)


def is_blank(text: str) -> bool:
    """A photo, or white space: at most a caption and specks. Any run of figures is not blank."""
    tokens = text.split()
    return (sum(1 for t in tokens if re.search(r"[^\W\d_]{3}", t)) < 12
            and sum(1 for t in tokens if re.search(r"\d", t)) < 3)


def read_in_columns(image, ocr: Callable[[object], str], depth: int = 0) -> str:
    """The text of a page image in reading order. `ocr` reads one image."""
    if image is None:
        return ""
    found = find_columns(image) if depth < MAX_DEPTH else None
    if found is not None:
        from PIL import ImageOps

        def read(box: Box) -> str:
            piece = ImageOps.expand(image.crop(box).convert("L"), border=PADDING, fill=255)
            return read_in_columns(piece, ocr, depth + 1)

        above, left, right, below = found
        first = read(left)
        if is_prose(first) or is_blank(first):
            second = read(right)
            # One side may be a full-page photo beside a page of text.
            if (is_prose(first) or is_prose(second)) and all(is_prose(t) or is_blank(t) for t in (first, second)):
                parts = [read(above) if above else "", first, second, read(below) if below else ""]
                return "\n\n".join(p.strip() for p in parts if p.strip())
    return ocr(image)
