"""A charity's Statement of Financial Activities: its income and net income/(expenditure).

The statement has a column per fund ("Unrestricted", "Restricted", "Endowment") and a
"Total" column, for this year and often last year. Only the Total columns are the charity's
figures, so a column is read only when a heading says "Total"; without one nothing is read.
The fund columns are used for one thing: each row's funds must add up to its total.

Income is everything received, donations and grants included, so it is not turnover, and net
income is not a profit before tax. They have their own field names for that reason.
"""

from __future__ import annotations

import re
from dataclasses import replace

from .scan_ocr import Word, lines_of
from .scan_table import (
    DASH,
    YEAR,
    Row,
    Table,
    clean_label,
    close,
    join_split_numbers,
    parse_number,
    restore_decimals,
    unit_and_source,
)

_TOTAL_HEADING = re.compile(r"totals?", re.I)
_IN = re.compile(r"^(income|incoming resources)\b", re.I)
_OUT = re.compile(r"^(expenditure|resources (expended|used))\b", re.I)
_EXPENDITURE = re.compile(r"^total\s*(expenditure|resources\s*(expended|used))( on)?$", re.I)
_INCOME = re.compile(r"^total\s*(income(\s*and\s*endowments)?|incoming\s*resources)$", re.I)
# A speck on a scan turns a thousands comma into a semicolon: "123;456".
_SPECKED_COMMA = re.compile(r"(?<=\d);(?=\d{3}(?!\d))")
# Rows between total expenditure and net income that move it: investment gains and tax.
_MOVES = re.compile(r"gain|loss|\btax", re.I)
_NET = re.compile(r"^net\s*[()/ ]*(income|expenditure|incoming|outgoing)", re.I)
# Some statements print no net income line, only this one. The SORP's order is investment gains,
# net income, transfers (nil in a total column), other recognised gains: so the two are the same
# figure, unless this statement puts its investment gains further down (see _check_movement).
NET_MOVEMENT = re.compile(
    r"^net\s*movement\s*(in|of)\s*(total\s*)?funds?\s*before\s*(all\s*)?other\s*"
    r"(recogni[sz]ed\s*)?(gains|losses|\(losses|\(gains)", re.I)
_INVESTMENT_MOVE = re.compile(
    r"(invest|realised).*(gain|loss)|(gain|loss).*(invest|realised)"
    r"|(revaluation|(market|fair)\s*value).*invest|invest.*(revaluation|(market|fair)\s*value)", re.I)
# "Net income before tax" is shown as it is. Any other "before ..." may be before investment gains
# (see _check_before): "before transfers" too, as pre-2015 statements put the gains after transfers.
_BEFORE_TAX = re.compile(r"before\s*tax(?!.*(gain|loss|invest|recogni|revalu|transfer))", re.I)


def _is_figure(text: str) -> bool:
    return bool(parse_number(text)) and len(re.sub(r"\D", "", text)) >= 3 and not YEAR.match(text)


def _clusters(edges: list[float], gap: float) -> list[list[float]]:
    out: list[list[float]] = []
    for x in sorted(edges):
        if out and x - out[-1][-1] < gap:
            out[-1].append(x)
        else:
            out.append([x])
    return out


def _columns(words: list[Word], page_width: float, top: float) -> list[float]:
    """Right edges of the columns of figures. A fund with nothing in it is a column of dashes."""
    body = [w for w in words if w.yc >= top and w.x0 > page_width * 0.3]
    gap = page_width * 0.025
    found = [c for c in _clusters([w.x1 for w in body if _is_figure(w.text)], gap) if len(c) >= 2]
    columns = [sorted(c)[len(c) // 2] for c in found]
    dashes = [w.x1 for w in body if DASH.match(w.text)
              and all(abs(w.x1 - x) > page_width * 0.04 for x in columns)]
    columns += [sorted(c)[len(c) // 2] for c in _clusters(dashes, gap) if len(c) >= 3]
    return sorted(columns)


def _total_columns(words: list[Word], columns: list[float], top: float,
                   page_width: float) -> tuple[list[int], float] | None:
    """(the columns to read, this year's first; the headings' height on the page)."""
    above = [w for w in words if w.yc < top and w.x0 > page_width * 0.3]
    totals: dict[int, float] = {}
    for w in above:
        if _TOTAL_HEADING.fullmatch(w.text.strip(".,:*'")):
            i = min(range(len(columns)), key=lambda k: abs(columns[k] - w.x1))
            if abs(columns[i] - w.x1) < page_width * 0.07:
                totals[i] = w.yc
    found = sorted(totals)
    if not 1 <= len(found) <= 2:
        return None

    def year(i: int) -> str | None:
        near = [w.text.strip(".,*") for w in above if abs(w.x1 - columns[i]) < page_width * 0.06]
        return next((t for t in reversed(near) if YEAR.match(t)), None)

    if len(found) == 1:
        # "... Total 2025 | 2024": last year's one column, headed by its year alone.
        i = found[0]
        if i == len(columns) - 2 and year(i) and year(i + 1) and year(i + 1) < year(i):
            found.append(i + 1)
    elif year(found[0]) and year(found[1]) and year(found[0]) < year(found[1]):
        found.reverse()
    return found, min(totals.values())


def parse_sofa(words: list[Word], page_width: float, page_height: float) -> Table | None:
    """A table of the Total columns only ("cur", "prior"). Each row's `funds` says whether
    the fund columns beside a total add up to it."""
    words = [replace(w, text=_SPECKED_COMMA.sub(",", w.text)) for w in words]
    lines = [join_split_numbers(line) for line in lines_of(words)]
    words = [w for line in lines for w in line]
    top = min((w.yc for w in words if w.x0 > page_width * 0.3 and _is_figure(w.text)), default=None)
    if top is None:
        return None
    heights = sorted(w.y1 - w.y0 for w in words)
    top -= heights[len(heights) // 2] / 2
    columns = _columns(words, page_width, top)
    if not columns:
        return None
    found = _total_columns(words, columns, top, page_width)
    if not found:
        return None
    chosen, header_y = found
    spacing = min((b - a for a, b in zip(columns, columns[1:], strict=False)), default=page_width * 0.15)
    left_edge = columns[0] - spacing * 0.9  # left of this: labels and note numbers
    funds = {}  # chosen column -> the fund columns that make it up
    start = 0
    for i in sorted(chosen):
        funds[i] = range(start, i)
        start = i + 1

    rows: list[Row] = []
    section, pending = None, ""
    section_start = 0  # rows[section_start:] are the lines of the section being read
    for line in lines:
        if line[0].yc <= header_y + 2:
            continue
        label_words, cells = [], {}
        for w in line:
            parsed = parse_number(w.text) if w.x1 > left_edge else None
            is_dash = DASH.match(w.text) and w.x1 > left_edge
            if parsed is None and not is_dash:
                if not cells and w.x0 < columns[0] - spacing * 0.5:
                    label_words.append(w.text)
                continue
            i = min(range(len(columns)), key=lambda k: abs(columns[k] - w.x1))
            if abs(columns[i] - w.x1) < page_width * 0.04:
                cells[i] = (0.0, 0, w.text) if is_dash else (parsed[0], parsed[1], w.text)
        label = " ".join(label_words).strip(" .:;,-_")
        if not label and cells and all(YEAR.match(c[2]) for c in cells.values()):
            continue  # the years under the headings
        # A label wrapped onto a second line. Or investment gains whose figures a skewed scan put
        # on their own line, which _check_before must not miss.
        if pending and (label[:1].islower() or not label and _INVESTMENT_MOVE.search(pending)):
            label = f"{pending} {label}".strip()
        if not cells:
            name = clean_label(label)
            if _IN.search(name) or _OUT.search(name):
                section, section_start = "in" if _IN.search(name) else "out", len(rows)
            pending = label
            continue
        pending = ""
        values, adds = {}, {}
        for slot, i in enumerate(chosen):
            if i not in cells:
                continue
            values[slot] = cells[i]
            parts = [cells[k] for k in funds[i] if k in cells]
            if parts:
                decimals = max(cells[i][1], *(p[1] for p in parts))
                adds[slot] = close(sum(p[0] for p in parts), cells[i][0], decimals)
        if not values:
            continue
        # Inside a section its sum is often labelled "Total" alone, or not at all. An unlabelled
        # line must add up to be the sum: OCR can also split a line's figures from its label.
        name = clean_label(label).lower()
        if section and (name == "total" or not name and _sums(rows[section_start:], values)):
            label = "Total income" if section == "in" else "Total expenditure"
        if _INCOME.search(clean_label(label)) or _EXPENDITURE.search(clean_label(label)):
            section = None
        rows.append(Row(label, values, line[0].yc, adds))
    if not rows:
        return None
    restore_decimals(rows)
    _sign_net_rows(rows)
    _check_movement(rows)
    _check_before(rows)
    unit, stated = unit_and_source(words, header_y, page_height)
    names = ("cur", "prior")
    return Table([(columns[i], names[slot]) for slot, i in enumerate(chosen)], unit, rows, header_y,
                 unit_stated=stated)


def _sums(above: list[Row], values: dict[int, tuple[float, int, str]]) -> bool:
    """Whether the lines above add up to these figures, in either year."""
    for col, (value, decimals, _) in values.items():
        parts = [r.values[col][0] for r in above if col in r.values]
        if value and parts and close(sum(parts), value, decimals):
            return True
    return False


def net_of_rows(rows: list[Row], net: Row, col: int) -> list[float]:
    """What `net` should be by the rows above it: income less expenditure, with and without
    investment gains and tax. Empty when income or expenditure wasn't read."""
    def above(pattern: re.Pattern[str]) -> Row | None:
        return next((r for r in rows if r.y < net.y and col in r.values
                     and pattern.search(clean_label(r.label))), None)

    income, spent = above(_INCOME), above(_EXPENDITURE)
    if income is None or spent is None:
        return []
    before = income.values[col][0] - abs(spent.values[col][0])
    moves = [r.values[col][0] for r in rows
             if spent.y < r.y < net.y and col in r.values and _MOVES.search(r.label)
             and not _NET.search(clean_label(r.label)) and "before" not in r.label.lower()]
    return [before + sum(moves), before]


def _gains_below(rows: list[Row], net: Row, col: int) -> bool:
    """Whether a non-zero investment gain or loss is printed below `net`, so is not in it."""
    return any(r.y > net.y and r.values.get(col, (0,))[0] and _INVESTMENT_MOVE.search(r.label)
               for r in rows)


def _check_movement(rows: list[Row]) -> None:
    """Keep a "net movement in funds before other recognised gains" figure only where it is
    certainly net income: income less expenditure, plus the gains and tax above it, with no
    investment gain or loss below it. Anything else is dropped, so it is never shown."""
    for row in rows:
        if not NET_MOVEMENT.search(clean_label(row.label)):
            continue
        for col, (value, decimals, _) in list(row.values.items()):
            expected = net_of_rows(rows, row, col)[:1]  # with the gains, not without
            if _gains_below(rows, row, col) or not any(close(e, value, decimals) for e in expected):
                del row.values[col]


def _check_before(rows: list[Row]) -> None:
    """Drop a "net income before ..." figure that leaves out an investment gain or loss: the SORP
    (FRS 102) puts those above net income. A net income line with no "before" is preferred anyway
    (scan_table.py). Failing that, a movement line further down that passed _check_movement is
    used, for both years, so the whole "before" line goes."""
    for row in rows:
        name = clean_label(row.label)
        if not (_NET.search(name) and re.search("before", name, re.I)) \
                or _BEFORE_TAX.search(name):
            continue
        left_out = [col for col in row.values if _gains_below(rows, row, col)]
        if left_out and any(r.y > row.y and r.values and NET_MOVEMENT.search(clean_label(r.label))
                            for r in rows):
            left_out = list(row.values)
        for col in left_out:
            del row.values[col]


def _sign_net_rows(rows: list[Row]) -> None:
    """A line labelled only "Net expenditure" may print a deficit without brackets."""
    for row in rows:
        name = clean_label(row.label)
        if not _NET.search(name) or re.search(r"income|incoming", name, re.I):
            continue
        for col, (value, decimals, raw) in list(row.values.items()):
            expected = net_of_rows(rows, row, col)
            as_printed = any(close(e, value, decimals) for e in expected)
            if value > 0 and not as_printed:
                row.values[col] = (-value, decimals, raw)
