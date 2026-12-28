"""Segment layouts: "Retail | Online | Total 2024 | Total 2023".

The table parser takes the LEFTMOST column of a year (meant for group before company), which
in a segment layout is the first segment. The accounting checks cannot catch that: every
segment column adds up on its own, and next year's filing has the same layout, so the
cross-year check agrees too. So the "Total" column must be chosen up front.
"""

from __future__ import annotations

import re
from collections.abc import Callable

_TOTAL = re.compile(r"total", re.I)
_FIGURE = re.compile(r"^[(\[{]?[-–—−]?[£$€]?\d[\d,.'’]*[)\]}]?\*?$|^[-–—−~_]+$")


def total_columns(words: list, clusters: list[float], header_y: float, page_width: float,
                  n_periods: int) -> tuple[list[tuple[float, int]], Callable[[object], bool]] | None:
    """`clusters` are the right edges of the figure columns, left to right. Returns
    (anchors as (right edge, period number), a test for words belonging to other columns),
    or None when this is not a segment layout."""
    if len(clusters) <= n_periods or not words:
        return None
    heights = sorted(w.y1 - w.y0 for w in words)
    h = heights[len(heights) // 2]
    columns: set[int] = set()
    for w in words:
        if not _TOTAL.fullmatch(w.text.strip(".,:*")) or w.x0 <= page_width * 0.4:
            continue  # left of 40% is a row label ("Total equity"), not a column heading
        if not header_y - 6 * h <= w.yc <= header_y + 4 * h:
            continue
        i = min(range(len(clusters)), key=lambda k: abs(clusters[k] - w.x1))
        if abs(clusters[i] - w.x1) < page_width * 0.06:
            columns.add(i)
    found = sorted(columns)
    if len(found) == n_periods:
        chosen = found
    elif len(found) == 1 and n_periods == 2 and found[0] + 1 < len(clusters):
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
