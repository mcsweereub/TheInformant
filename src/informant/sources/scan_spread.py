"""Group and company (or charity) statements printed side by side.

Two shapes. Some filings are scanned two sheets to one sideways page, each half with its own
heading and row labels: read as one page, figures from the two sides get mixed (measured: a
charity's balance sheet taken for the group's). Such a page is cut at its blank middle margin
and each half is treated as a page. Others are one table with a pair of year columns for the
group and another for the company: the headings above say which is which.
"""

from __future__ import annotations

import re

from PIL import Image

_GROUP = re.compile(r"consolidated|\bgroup\b", re.I)
_COMPANY = re.compile(r"\b(company|charity|parent|society|association|trust)\b", re.I)
# A page heading: enough to say that a half is a page of its own, not the rest of a table.
_TITLE = re.compile(r"balance sheet|statement|\baccount\b|\bnotes to\b|\breport\b", re.I)


_TITLE_WORD = re.compile(r"balance|sheets?|statements?|financial|cash|and|&", re.I)


# --- two sheets scanned as one sideways page ----------------------------------------------------


def gutter(img: Image.Image) -> int | None:
    """The x to cut at if the page is wide and has a blank vertical band down its middle."""
    width, height = img.size
    if width < 1.2 * height:
        return None
    # The top and bottom tenth are left out: scanner borders run right across them.
    ink = img.crop((0, height // 10, width, height - height // 10)).point(lambda p: 255 if p < 128 else 0)
    # Share of dark pixels in each of 500 vertical strips (0-255); a speck or two is allowed.
    strips = list(ink.resize((500, 1), Image.BOX).tobytes())
    best = (0, 0)
    start = None
    for i in range(150, 351):  # the middle 40% of the page
        if i < 350 and strips[i] <= 1:
            start = i if start is None else start
        elif start is not None:
            if i - start > best[1] - best[0]:
                best = (start, i)
            start = None
    a, b = best
    # At least 5% of the width, reaching the centre, with print on both sides.
    if b - a < 25 or b < 200 or a > 300 or max(strips[:a], default=0) <= 1 or max(strips[b:]) <= 1:
        return None
    return round((a + b) / 2 * width / 500)


def own_page(text: str) -> bool:
    """Whether the OCR text of one half reads like a page of its own. The other half of a
    wide table has no heading, and a "(continued)" half belongs with what came before."""
    top = [line for line in text.splitlines() if line.strip()][:8]
    return any(_TITLE.search(line) for line in top) and not any(re.search("continued", x, re.I) for x in top)


def owner(heading: str) -> str | None:
    """"group", "company" or None (the heading doesn't say)."""
    if _GROUP.search(heading):
        return "group"
    return "company" if _COMPANY.search(heading) else None


# --- one table with a pair of year columns for each ----------------------------------------------


def group_pair(lines: list, xs: list[float], header_y: float) -> int | None:
    """For year headings that repeat a pair ("2025 2024 2025 2024"): which pair is the
    group's, 0 (left) or 1 (right); None when the headings don't say. `lines` are the page's
    words in lines, `xs` the centres of the four year headings."""
    heights = sorted(w.y1 - w.y0 for line in lines for w in line)
    h = heights[len(heights) // 2]
    spacing = min(b - a for a, b in zip(xs, xs[1:], strict=False))
    middle = (xs[1] + xs[2]) / 2
    votes = set()
    for line in lines:
        # A title ("Consolidated and Company Balance Sheets") says nothing about columns.
        if any(_TITLE_WORD.fullmatch(w.text) for w in line):
            continue
        for w in line:
            centre = (w.x0 + w.x1) / 2
            if not (header_y - 6 * h <= w.yc <= header_y + 2 * h and centre > xs[0] - 0.6 * spacing):
                continue
            who = owner(w.text)
            if who:
                pair = 0 if centre < middle else 1
                votes.add(pair if who == "group" else 1 - pair)
    return votes.pop() if len(votes) == 1 else None


# A company's name or number, not a column heading: "Foo Group Limited", "Company number 0123".
_NAME = re.compile(r"limited|ltd\.?|plc|llp|number.*|no\.?|reg.*", re.I)


def owners_above(lines: list, header_y: float) -> bool:
    """Whether the headings name both a group and a company (or charity...) column."""
    heights = sorted(w.y1 - w.y0 for line in lines for w in line)
    h = heights[len(heights) // 2]
    who = {owner(w.text) for line in lines for w in line if abs(w.yc - header_y) <= 6 * h
           and not any(_TITLE_WORD.fullmatch(x.text) or _NAME.fullmatch(x.text) for x in line)}
    return {"group", "company"} <= who


def group_first(lines: list, xs: list[float], header_y: float) -> bool:
    """For "2025 2025 2024 2024", a group and a company column in each year: is the left one of
    each year headed as the group's? Only then is reading it safe."""
    heights = sorted(w.y1 - w.y0 for line in lines for w in line)
    h = heights[len(heights) // 2]
    votes: dict[int, set] = {}
    for line in lines:
        if any(_TITLE_WORD.fullmatch(w.text) or _NAME.fullmatch(w.text) for w in line):
            continue
        for w in line:
            centre, who = (w.x0 + w.x1) / 2, owner(w.text)
            if who and abs(w.yc - header_y) <= 6 * h and centre > xs[0] - 0.6 * (xs[1] - xs[0]):
                votes.setdefault(min(range(4), key=lambda i: abs(xs[i] - centre)), set()).add(who)
    return votes.get(0) == votes.get(2) == {"group"}


def repeats_a_pair(years: list[str]) -> bool:
    return len(years) == 4 and years[0] != years[1] and years[:2] == years[2:]
