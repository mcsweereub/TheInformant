"""Extra columns: "Retail | Online | Total", or "Underlying | Exceptional | Statutory".

The table parser takes the LEFTMOST column of a year (meant for group before company), which
in these layouts is one segment, or the figure before one-off costs (measured on Wates 2024:
profit before tax 31.4m "underlying" against 2.6m statutory). The accounting checks cannot
catch that: each column adds up on its own, and next year's filing repeats the layout, so the
cross-year check agrees too. So the "Total" or "Statutory" column must be chosen up front, and
where it can't be, the figures must not count as verified.
"""

from __future__ import annotations

import re
from collections.abc import Callable

_TOTAL = re.compile(r"total|statutory", re.I)
# Headings that say one of the columns is not the accounts' own figure.
_ADJUSTED = re.compile(r"underlying|adjusted|exceptional|non-?underlying|headline|pro-?forma|adjustment|discontinued", re.I)
_FIGURE = re.compile(r"^[(\[{]?[-–—−]?[£$€]?\d[\d,.'’]*[)\]}]?\*?$|^[-–—−~_]+$")


def _heading_words(words: list, header_y: float, page_width: float) -> tuple[list, float]:
    """Words where column headings sit, and the usual text height. Left of 40% is a row
    label ("Total equity"), not a heading."""
    heights = sorted(w.y1 - w.y0 for w in words)
    h = heights[len(heights) // 2]
    # Headings run down to the first figure (a year is not a figure), 12 lines at most.
    figures = [w.yc for w in words if w.x0 > page_width * 0.4 and w.yc > header_y + h
               and _FIGURE.match(w.text) and len(re.sub(r"\D", "", w.text)) >= 3
               and not re.fullmatch(r"(19|20)\d\d", w.text)]
    bottom = max(header_y + 4 * h, min(min(figures, default=0) - h / 2, header_y + 12 * h))
    return [w for w in words if w.x0 > page_width * 0.4 and header_y - 6 * h <= w.yc <= bottom], h


def adjusted_columns(words: list, header_y: float, page_width: float) -> bool:
    """True if a column heading says "underlying", "exceptional" and the like."""
    if not words:
        return False
    return any(_ADJUSTED.search(w.text) for w in _heading_words(words, header_y, page_width)[0])


def total_columns(words: list, clusters: list[float], header_y: float, page_width: float,
                  n_periods: int) -> tuple[list[tuple[float, int]], Callable[[object], bool]] | None:
    """`clusters` are the right edges of the figure columns, left to right. Returns
    (anchors as (right edge, period number), a test for words belonging to other columns),
    or None when the columns can't be told apart this way."""
    if len(clusters) <= n_periods or not words:
        return None
    columns: dict[int, str] = {}
    for w in _heading_words(words, header_y, page_width)[0]:
        heading = w.text.strip(".,:*").lower()
        if not _TOTAL.fullmatch(heading):
            continue
        i = min(range(len(clusters)), key=lambda k: abs(clusters[k] - w.x1))
        if abs(clusters[i] - w.x1) < page_width * 0.06:
            columns[i] = heading
    found = sorted(columns)
    if len(found) == n_periods:
        chosen = found
    elif len(found) == 1 and n_periods == 2 and found[0] + 1 < len(clusters) \
            and columns[found[0]] == "total":
        chosen = [found[0], found[0] + 1]  # "... Total | prior year"
    else:
        return None
    anchors = [(clusters[i], period) for period, i in enumerate(chosen)]
    unwanted = [x for i, x in enumerate(clusters) if i not in chosen]
    wanted = [x for x, _ in anchors]

    def ignore(w) -> bool:
        if w.yc <= header_y + 2 or not _FIGURE.match(w.text):
            return False
        nearest_unwanted = min(abs(w.x1 - x) for x in unwanted)
        return nearest_unwanted < page_width * 0.03 and nearest_unwanted < min(abs(w.x1 - x) for x in wanted)

    return anchors, ignore
