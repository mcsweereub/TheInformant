"""Read headline figures from OCR'd statement pages with a rule-based row parser, then
check them with accounting arithmetic.

The idea: a primary statement is a table of rows "label  [note]  this-year  last-year".
Find the year header to locate the value columns, read each row's label and the numbers
under each column, pick the rows we want by their label, and check them against
identities that must hold (net assets = total equity, PBT + tax = profit for the year...).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .scan_ocr import Word, lines_of
from .scan_spread import group_first, group_pair, owners_above, repeats_a_pair
from .scan_totals import adjusted_columns, total_columns

# --- numbers ---------------------------------------------------------------------------------

_OCR_DIGIT = str.maketrans({"O": "0", "o": "0", "D": "0", "Q": "0", "l": "1", "I": "1", "|": "1",
                            "i": "1", "S": "5", "s": "5", "§": "5", "B": "8", "Z": "2", "z": "2", "g": "9"})
NUM_TOKEN = re.compile(r"^[(\[{]?[-–—−]?[£$€]?[0-9OoDQlI|iSs§BZzg][0-9OoDQlI|iSs§BZzg,.'’ ]*[)\]}]?\*?$")
DASH = re.compile(r"^[-–—−~]+$")  # a dash means nil; lone dots and colons are specks


def parse_number(tok: str) -> tuple[float, int] | None:
    """'(1,113.9)' -> (-1113.9, 1); '1,203' -> (1203.0, 0). Returns (value, decimals).
    Letters that OCR commonly confuses with digits are mapped, but the token must contain
    at least one real digit."""
    t = tok.strip().rstrip("*")
    # Figures in UK accounts don't carry a '$'; before a digit it is a misread '5' ("$67,903").
    t = re.sub(r"^([(\[{]?)\$(?=\d)", r"\g<1>5", t)
    if not re.search(r"\d", t) or not NUM_TOKEN.match(t):
        return None
    neg = t[0] in "([{-–—−" or t.endswith(")")
    core = re.sub(r"[()\[\]{}£$€\-–—−'’ ]", "", t).translate(_OCR_DIGIT)
    if not re.fullmatch(r"[0-9.,]+", core):
        return None
    # A trailing ".d" or ".dd" is a decimal; any other '.' is a misread thousands comma.
    m = re.fullmatch(r"([0-9.,]*?)[.,]?([.])(\d{1,2})", core)
    if m and not re.fullmatch(r"\d{1,3}([.,]\d{3})+", core):
        whole = re.sub(r"[.,]", "", m.group(1))
        value, decimals = float(f"{whole or 0}.{m.group(3)}"), len(m.group(3))
    else:
        whole = re.sub(r"[.,]", "", core)
        if not whole:
            return None
        value, decimals = float(whole), 0
    return (-value if neg else value), decimals


# --- table structure ---------------------------------------------------------------------------

YEAR = re.compile(r"^(?:19|20)\d\d$")
DATE = re.compile(r"^\d{1,2}[./]\d{1,2}[./]((?:19|20)?\d\d)$")  # "31.3.24", "31/12/2023"


@dataclass
class Row:
    label: str
    values: dict[int, tuple[float, int, str]]  # column index -> (value, decimals, raw token)
    y: float
    # charity statements only (scan_sofa.py): by column, do the fund columns add up to the total?
    funds: dict[int, bool] = field(default_factory=dict)
    lost_point: set[int] = field(default_factory=set)  # columns whose figure may be ten times too big


@dataclass
class Table:
    columns: list[tuple[float, str]]  # (x centre, header text e.g. "2024")
    unit: str | None
    rows: list[Row]
    header_y: float
    unsure: bool = False  # can't tell which column is the accounts' own figure
    unit_stated: bool = False  # the unit is printed in this page's own column headings


UNIT_PATTERNS = [
    # A bare "m" only counts when it follows a "£" token (see detect_unit): on its own it is
    # usually OCR noise from a box edge (measured: Wates). "e" and "f" are a misread "£" only at the
    # start of a word: not the end of "AFM" or "item" (measured: AFM Wealth, shown in millions).
    (re.compile(r"([£$€]|(?<![A-Za-z])[ef])\s*['’`]?\s*m(n|illions?)?$|millions", re.I), "millions"),
    # "000" must not be part of a number: not the end of 500,000, nor the start of a company
    # number such as 00068835 printed under a balance sheet in whole pounds (measured: Reliance).
    (re.compile(r"(£|\$|€|e|f)?\s*['’`]?\s*(?<![\d,.])000(?![,.]?\d)|thousands|[£$€]thousand$", re.I), "thousands"),
    (re.compile(r"(£|\$|€)\s*(bn|billions?$)", re.I), "billions"),
]


def detect_unit(words: list[Word], header_y: float, height: float) -> str | None:
    """The unit in the column headings ('£m', "£'000", '£'); else the most common unit
    token anywhere on the page."""
    return unit_and_source(words, header_y, height)[0]


def unit_and_source(words: list[Word], header_y: float, height: float) -> tuple[str | None, bool]:
    """detect_unit, plus whether the column headings themselves state that unit (rather than
    it being picked up elsewhere on the page). With no year headings found (header_y < 0)
    there are no headings to state it."""
    def unit_of(tok: str) -> str | None:
        tok = tok.strip(".,:;")
        for pattern, unit in UNIT_PATTERNS:
            if pattern.search(tok) and len(tok) <= 10:
                return unit
        return None

    # OCR may split "£m" into "£" and "m", and "$ million" is printed as two words: join a lone
    # currency sign with the next word.
    joined: list[Word] = []
    for line in lines_of(words):
        out: list[Word] = []
        for w in line:
            p = out[-1] if out else None
            if p and re.fullmatch(r"[£$€]", p.text) and w.x0 - p.x1 < (w.y1 - w.y0) \
                    and re.fullmatch(r"(?i:m|mn|millions?|bn|billions?|thousands?)|['’`]?000", w.text):
                out[-1] = Word(p.text + w.text, p.x0, p.y0, w.x1, w.y1, p.conf)
            else:
                out.append(w)
        joined.extend(out)
    words = joined
    near = [w.text for w in words if abs(w.yc - header_y) < height * 0.08]
    headed = header_y >= 0
    for tok in near:
        if unit_of(tok):
            return unit_of(tok), headed
    # A bare currency sign over the columns means whole pounds. One over each column is a heading,
    # which beats whatever looks like a unit elsewhere on the page.
    sign = re.compile(r"[£$€][.:,'`’]?")
    if headed and sum(bool(sign.fullmatch(t)) for t in near) >= 2:
        return "units", True
    # A line that is only the same unit twice or more heads the columns, even where the years above
    # it couldn't be read (a ruled line through them).
    for line in lines_of(words):
        found = [unit_of(w.text) for w in line
                 if not re.fullmatch(r"(?i)notes?|restated|[^A-Za-z0-9£$€]+", w.text)]
        if len(found) >= 2 and found[0] and len(set(found)) == 1:
            return found[0], True
    counts: dict[str, int] = {}
    for w in words:
        u = unit_of(w.text)
        if u:
            counts[u] = counts.get(u, 0) + 1
    if counts:
        return max(counts, key=counts.get), False
    if any(sign.fullmatch(w.text) for w in words):
        return "units", headed and any(sign.fullmatch(t) for t in near)
    return None, False


def year_headings(line: list[Word]) -> list[tuple[Word, str]]:
    """The year headings on a line. A ruled line beside a heading is read as part of it ("2024]",
    "2024|", or "20241"); missing that column would take last year's for this year's (measured: BP).
    A trailing "1" is only forgiven beside a year read cleanly."""
    out, barred = [], []
    for w in line:
        text = w.text.strip(".,*|[]{}!'\"‘’“”·")  # and specks read as quote marks
        if YEAR.match(text):
            out.append((w, text))
        elif len(text) == 5 and text[-1] in "1Il" and YEAR.match(text[:4]):
            barred.append((w, text[:4]))
    return sorted(out + barred, key=lambda pair: pair[0].x0) if out else []


def _newest_above(lines: list[list[Word]], headers: list[tuple[float, str]],
                  header_y: float) -> list[tuple[float, str]]:
    """The newest year's column when its heading sits a line higher than the others, under a longer
    title ("Year ended 31 December / 2024" beside "2023"): [(x, year)], or nothing."""
    (first, year), gap = headers[0], headers[1][0] - headers[0][0]
    for line in lines:
        for w, text in year_headings(line):
            x = (w.x0 + w.x1) / 2
            if 0 < header_y - w.yc <= 2 * (w.y1 - w.y0) and 0.5 * gap < first - x < 1.5 * gap \
                    and int(text) == int(year) + 1:
                return [(x, text)]
    return []


def find_columns(lines: list[list[Word]]) -> tuple[list[tuple[float, str]], float] | None:
    """The first line near the top with two or more year headings."""
    for line in lines[:40]:
        years = year_headings(line)
        if len(years) < 2:
            # Dates as headings, but not a sentence that happens to hold two dates.
            dates = [(w, m.group(1)) for w in line if (m := DATE.match(w.text.strip(".,*")))]
            words = [w for w in line if re.fullmatch(r"[A-Za-z]{2,}", w.text) and w.text.lower() not in ("restated", "note", "notes")]
            if len(dates) >= 2 and not words:
                years = [(w, y if len(y) == 4 else "20" + y) for w, y in dates]
        if len(years) >= 2:
            found = [((w.x0 + w.x1) / 2, y) for w, y in years]
            return _newest_above(lines, found, line[0].yc) + found, line[0].yc
    return None


def _stepped_years(lines: list[list[Word]], headers: list[tuple[float, str]],
                   header_y: float) -> list[tuple[float, str]]:
    """Group and company columns whose years aren't all on one line ("The Group 2025" beside "The
    Group 2024 Restated"): add the years printed just above or below, over other columns."""
    out = list(headers)
    gap = min((b - a for (a, _), (b, _) in zip(headers, headers[1:], strict=False)), default=0.0)
    height = next(w.y1 - w.y0 for line in lines for w in line)
    for line in lines:
        years = [w for w in line if YEAR.match(w.text.strip(".,*"))]
        if len(years) != len(headers) or not 0 < abs(line[0].yc - header_y) <= 4 * height:
            continue
        centres = [((w.x0 + w.x1) / 2, w.text.strip(".,*")) for w in years]
        if all(abs(x - known) > gap / 2 for x, _ in centres for known, _ in out):
            out += centres
    return sorted(out)


def columns_from_numbers(words: list[Word], page_width: float) -> list[tuple[float, str]] | None:
    """No year header: find value columns as clusters of right-aligned figures. The two
    leftmost big clusters right of the page middle are this year and last year (UK accounts
    put the current year first)."""
    edges = sorted(w.x1 for w in words if parse_number(w.text) and w.x0 > page_width * 0.4
                   and (len(re.sub(r"\D", "", w.text)) >= 3 or "." in w.text))
    clusters: list[list[float]] = []
    for x in edges:
        if clusters and x - clusters[-1][-1] < page_width * 0.03:
            clusters[-1].append(x)
        else:
            clusters.append([x])
    big = [c for c in clusters if len(c) >= 5]
    if len(big) < 2:
        return None
    # Segment columns ("Retail | Other | Total | Prior year"): the column headed "Total"
    # is this year, the one after it last year.
    totals = [w for w in words if re.fullmatch(r"total", w.text.strip(".,:"), re.I)
              and w.x0 > page_width * 0.4]
    if len(big) > 2 and totals:
        tx = totals[0].x1
        i = min(range(len(big)), key=lambda k: abs(max(big[k]) - tx))
        if i + 1 < len(big) and abs(max(big[i]) - tx) < page_width * 0.06:
            big = big[i:i + 2]
    # Figures are right-aligned: anchor each column a little left of its right edge.
    width = page_width * 0.04
    return [(sorted(c)[len(c) // 2] - width, label) for c, label in zip(big[:2], ("cur", "prior"), strict=False)]


def value_clusters(words: list[Word], page_width: float, below: float) -> list[float]:
    """Right edges of the columns of figures (figures are right-aligned), left to right."""
    edges = sorted(w.x1 for w in words if w.yc > below and w.x0 > page_width * 0.35
                   and parse_number(w.text) and (len(re.sub(r"\D", "", w.text)) >= 3 or "." in w.text))
    clusters: list[list[float]] = []
    for x in edges:
        if clusters and x - clusters[-1][-1] < page_width * 0.025:
            clusters[-1].append(x)
        else:
            clusters.append([x])
    return [sorted(c)[len(c) // 2] for c in clusters if len(c) >= 4]


def year_groups(labels: list[str]) -> list[int]:
    """Which period each year-headed column belongs to: 0 = this year, 1 = last year...
    Distinct years: latest first. Repeated pairs (2024 2024 2023 2023, cash flow
    sub-columns): by distinct year. All the same year (a prior period ending in early
    January, '1 January 2023' beside '31 December 2023'): by position, current year first."""
    distinct = sorted(set(labels), reverse=True)
    if len(distinct) == 1:
        return list(range(len(labels)))
    if len(distinct) > 2:  # misread years, or a longer summary: first year against the rest
        return [0 if label == labels[0] else 1 for label in labels]
    return [distinct.index(l) for l in labels]


_HEAD = re.compile(r"^[(\-–]?\d{1,3}$")
_GROUP = re.compile(r"^\d{3}([,.]\d{3})*\)?$")


def join_split_numbers(line: list[Word]) -> list[Word]:
    """OCR sometimes misses a thousands comma and splits '49,809' into '49' and '809'. Join a
    1-3 digit number to a following 3-digit group when the gap is narrower than the text height
    (real columns are far further apart)."""
    out: list[Word] = []
    for w in line:
        if out:
            p = out[-1]
            gap, h = w.x0 - p.x1, max(p.y1 - p.y0, w.y1 - w.y0)
            if _HEAD.match(p.text) and _GROUP.match(w.text) and 0 <= gap < h:
                out[-1] = Word(f"{p.text},{w.text}", p.x0, min(p.y0, w.y0), w.x1, max(p.y1, w.y1),
                               min(p.conf, w.conf))
                continue
        out.append(w)
    return out


_BEFORE_POINT = re.compile(r"^\(?\d{1,3}(,\d{3})*$")
_AFTER_POINT = re.compile(r"^[0-9OQ]\)?$")


def join_lost_points(line: list[Word]) -> list[Word]:
    """For a table in millions: a scan that lost a decimal point leaves "233 9" as two words.
    Join a number to a single digit that follows within the text height."""
    out: list[Word] = []
    for w in line:
        if out:
            p = out[-1]
            gap, h = w.x0 - p.x1, max(p.y1 - p.y0, w.y1 - w.y0)
            if _BEFORE_POINT.match(p.text) and _AFTER_POINT.match(w.text) and 0 <= gap < h:
                out[-1] = Word(f"{p.text}.{w.text}", p.x0, min(p.y0, w.y0), w.x1, max(p.y1, w.y1),
                               min(p.conf, w.conf))
                continue
        out.append(w)
    return out


def parse_table(words: list[Word], page_width: float, page_height: float) -> Table | None:
    lines = [join_split_numbers(line) for line in lines_of(words)]
    words = [w for line in lines for w in line]
    found = find_columns(lines)
    if unit_and_source(words, found[1] if found else -1.0, page_height)[0] in ("millions", "billions"):
        lines = [join_lost_points(line) for line in lines]
        words = [w for line in lines for w in line]
    right_aligned = unsure = False
    if found:
        headers, header_y = found
        owned = owners_above(lines, header_y)
        if owned and len({year for _, year in headers}) == 1:
            headers = _stepped_years(lines, headers, header_y)
        groups = year_groups([l for _, l in headers])
        clusters = value_clusters(words, page_width, header_y)
        n_periods = max(groups) + 1
        totals = total_columns(words, clusters, header_y, page_width, n_periods)
        unsure = (not totals and len(clusters) > n_periods
                  and adjusted_columns(words, header_y, page_width))
        if totals:
            # Segment columns: read only the "Total" ones, and drop the other figures.
            anchors, ignore = totals
            lines = [kept for line in lines if (kept := [w for w in line if not ignore(w)])]
            right_aligned = True
        elif len(headers) == n_periods and len(clusters) == 2 * n_periods:
            # Sub-columns: each period has an inner column (items) and an outer one
            # (totals), with the year written once above the pair.
            anchors = [(x, g) for x, g in zip(clusters, [g for g in range(n_periods) for _ in (0, 1)], strict=True)]
            right_aligned = True
        else:
            anchors = [(x, g) for (x, _), g in zip(headers, groups, strict=True)]
            years = [year for _, year in headers]
            if owned and len(set(years)) == 1:
                unsure = True  # a group and a company column, not this year and last year
            elif owned and groups == [0, 0, 1, 1] and not group_first(lines, [x for x, _ in headers], header_y):
                unsure = True
            if repeats_a_pair(years):
                # Group and company columns. The leftmost pair is read unless the headings
                # put the group on the right; when they say neither, nothing is certain.
                xs = [x for x, _ in headers]
                which = group_pair(lines, xs, header_y)
                if which is None:
                    unsure = True
                elif which == 1:
                    cut = (xs[1] + xs[2]) / 2
                    anchors = anchors[2:]
                    lines = [kept for line in lines if (kept := [
                        w for w in line if not (parse_number(w.text) or DASH.match(w.text))
                        or not xs[0] - (cut - xs[1]) < (w.x0 + w.x1) / 2 < cut])]
    else:
        cols = columns_from_numbers(words, page_width)
        if not cols:
            return None
        anchors, header_y = [(x, i) for i, (x, _) in enumerate(cols)], -1.0
    names = {0: "cur", 1: "prior"}
    columns = [(x, names.get(g, f"p{g}")) for x, g in anchors]
    xs = sorted(c[0] for c in columns)
    spacing = min((b - a for a, b in zip(xs, xs[1:], strict=False)), default=page_width * 0.15)
    left_edge = xs[0] - spacing * (0.4 if right_aligned else 0.75)  # left of this: notes and labels
    rows = []
    for line in lines:
        if line[0].yc <= header_y + 2:
            continue
        label_words, values, dist = [], {}, {}
        for w in line:
            x = w.x1 if right_aligned else (w.x0 + w.x1) / 2
            parsed = parse_number(w.text) if w.x1 > left_edge else None
            is_dash = DASH.match(w.text) and w.x0 > left_edge
            if parsed is None and not is_dash:
                if not values:
                    label_words.append(w.text)
                continue
            col = min(range(len(columns)), key=lambda i: abs(columns[i][0] - x))
            d = abs(columns[col][0] - x)
            if d > spacing * 0.7 or (col in dist and dist[col] <= d):
                continue  # too far from any column, or a nearer figure already fills it
            dist[col] = d
            values[col] = (0.0, 0, w.text) if is_dash else (parsed[0], parsed[1], w.text)
        label = " ".join(label_words).strip(" .:;,-_")
        if rows and not rows[-1].values and _continues(rows[-1].label, label):
            label = f"{rows.pop().label} {label}"
        if label or values:
            rows.append(Row(label, values, line[0].yc))
    if not found:  # two real years share most rows; inner/outer sub-columns hardly any
        filled = [r for r in rows if r.values]
        if len(filled) >= 4 and sum(len(r.values) > 1 for r in filled) < 0.2 * len(filled):
            for r in filled:
                r.values = {0: r.values.get(0) or r.values[1]}
            columns = columns[:1]
    restore_decimals(rows)
    unit, stated = unit_and_source(words, header_y, page_height)
    if unit in ("millions", "billions"):
        _doubt_whole_numbers(rows)
    return Table(columns, unit, rows, header_y, unsure, stated)


def _continues(above: str, label: str) -> bool:
    """Is `label` the rest of a label wrapped from the line above? Only where one of the two
    can't stand alone, so a section heading isn't glued to the first row under it."""
    return bool(above and label) and (label.startswith("before ")
                                      or bool(re.search(r"\b(and|to|from|of|being)$", above)))


def restore_decimals(rows: list[Row]) -> None:
    """In a table printed to one decimal place (£m), OCR sometimes drops the point
    ('47.8' -> '478'). Put it back; the arithmetic checks then confirm or reject it."""
    vals = [v for r in rows for v in r.values.values() if not DASH.match(v[2])]
    if len(vals) < 6 or sum(1 for v in vals if v[1] == 1) < 0.6 * len(vals):
        return
    for r in rows:
        for col, (value, decimals, raw) in list(r.values.items()):
            if decimals == 0 and not DASH.match(raw) and len(re.sub(r"\D", "", raw)) >= 2:
                r.values[col] = (value / 10, 1, raw + "~")


def _doubt_whole_numbers(rows: list[Row]) -> None:
    """In a table of millions printed to one decimal place, a figure read as a whole number has
    probably lost its point. Where too few kept theirs for restore_decimals to put it back, remember
    which these are: they are never shown as checked."""
    vals = [v for r in rows for v in r.values.values() if not DASH.match(v[2])]
    # a quarter, so the pence per share rows of a table in whole millions don't count
    if sum(v[1] == 1 for v in vals) < max(3, 0.25 * len(vals)):
        return
    for r in rows:
        r.lost_point = {col for col, (_, decimals, raw) in r.values.items()
                        if decimals == 0 and not DASH.match(raw) and len(re.sub(r"\D", "", raw)) >= 2}


# --- picking the figures ----------------------------------------------------------------------

def _patterns(*ps: str) -> list[re.Pattern[str]]:
    """Case-insensitive; a space in a pattern also matches no space (OCR writes 'Netassets')."""
    return [re.compile(p.replace(" ", r"\s*"), re.I) for p in ps]


# "Group statutory turnover" / "Group statutory profit before tax": large groups often show
# a figure including joint ventures first; the statutory one is the one to keep.
# "Profit", "(Loss)/profit", or the statutory formats' "Profit or loss".
_PL = r"(\(?(profit|loss)\)?)( ?(/|or) ?\(?(profit|loss)\)?)?"
LABELS: dict[str, list[re.Pattern[str]]] = {
    "turnover": _patterns(
        r"^(group )?statutory (turnover|revenue)",
        r"^(group |total )?(turnover|revenue|sales)\b(?!.*(cost|share|joint))",
        r"^total (operating )?income\b", r"^net (operating )?income\b", r"^income$"),
    # Banks. "Revenue" is deliberately absent: it can include all interest received.
    "total_income": _patterns(
        r"^(group )?(statutory )?total (operating )?income$",
        r"^(group )?(statutory )?net operating income$",
        # Small banks' own subtotal of interest and fees (Reliance).
        r"^(group )?(statutory )?operating income$"),
    "customer_deposits": _patterns(
        r"^customers?['’]? (accounts|deposits)$", r"^deposits( at amortised cost)? (from|by) customers$",
        r"^(amounts )?(due|owed) to customers$"),
    # Insurers. Two different measures, each with its own labels.
    "insurance_revenue": _patterns(r"^(group )?(total )?insurance revenue$"),
    "gross_written_premiums": _patterns(
        r"^(total )?gross (premiums? written|written premiums?)$"),
    "operating_profit": _patterns(
        r"^(group )?(statutory )?(operating|trading) (\(loss\)/|\(loss\) ?/ ?)?(profit|loss)(/\(loss\))?\b(?!.*before (exceptional|amort|impair|goodwill|depreciation|separately|adjust|non|(income )?tax))",
        r"^(profit|loss)( ?/ ?\(?(profit|loss)\)?)? from operations"),
    "profit_before_tax": _patterns(
        # Life insurers print a second figure that leaves out the tax they pay for
        # policyholders. That one is the shareholders' profit, so it comes first.
        rf"^(group )?(statutory )?{_PL} before (income )?tax(ation)? attributable to "
        r"shareholders['’ ]*(returns|profits?)?( from continuing operations)?$",
        rf"^(group )?(statutory )?{_PL}( on ordinary activities)? before (income )?tax(ation)?$",
        rf"^(group )?(statutory )?{_PL}( on ordinary activities)? before (income )?tax",
        r"^(group )?(profit|loss).{0,25}before (income )?tax",
        # NatWest's statutory line. Last, so a plain "profit before tax" line wins.
        rf"^(group )?(statutory )?operating {_PL} before (income )?tax(ation)?$",
        # "Operating profit, being profit before taxation" (Weatherbys).
        rf"^(group )?operating {_PL} +being (the )?{_PL}( on ordinary activities)? before (income )?tax(ation)?$"),
    "profit_after_tax": _patterns(
        r"^(group )?(\(?loss\)?|profit).{0,20}for the (financial )?(year|period)",
        r"(profit|loss).{0,20}after (income )?tax",
        r"^(retained )?(profit|loss)( ?/ ?\(?(profit|loss)\)?)? for the"),
    "net_assets": _patterns(
        r"^net (\(?liabilities\)?/|\(?liabilities\)? ?/ ?|\(?assets\)? ?/ ?)?\(?(assets|liabilities)\)?(/\(liabilities\))?$",
        r"^total equity( and shareholder['’]?s['’]? funds)?$",
        r"^total (shareholder ?['’]? ?s|members)['’]? (funds|equity|deficit)$",
        r"^(total )?equity shareholder ?['’]? ?s['’]? funds$", r"^shareholder ?['’]? ?s['’]? (funds|deficit)$",
        r"^net (assets|liabilities)\b(?!.*excluding)",
        r"^(total )?members['’]? funds$",  # mutuals have members, not shareholders
        r"^(total )?capital and reserves$"),
    # A charity's Statement of Financial Activities (scan_sofa.py).
    "charity_income": _patterns(
        r"^total income( and endowments)?$", r"^total incoming resources$"),
    "charity_net_income": _patterns(
        # The statement's own "net income/(expenditure)" line first; "before ..." lines only
        # when there is no other. Plain "Net movement in funds" is a different figure.
        r"^net [()/ ]*(income|expenditure|incoming|outgoing)(?!.*(before|from|asset))",
        r"^net [()/ ]*(income|expenditure|incoming|outgoing).*before (transfers|tax)",
        r"^net [()/ ]*(income|expenditure|incoming|outgoing)(?!.*(from|asset))",
        # Last resort: scan_sofa.py keeps this line's figure only where it equals net income.
        r"^net movement (in|of) (total )?funds? before (all )?other "
        r"(recogni[sz]ed )?(gains|losses|\(losses|\(gains)"),
    "cash": _patterns(
        r"^cash (at bank|and cash equivalents|in hand)", r"^cash$", r"^cash and short[- ]term deposits",
        r"^cash and balances at central banks?"),
}
STATEMENT_OF = {"total_income": "pl", "insurance_revenue": "pl", "gross_written_premiums": "pl",
                "customer_deposits": "bs", "turnover": "pl", "operating_profit": "pl", "profit_before_tax": "pl",
                "profit_after_tax": "pl", "net_assets": "bs", "cash": "bs",
                "charity_income": "sofa", "charity_net_income": "sofa"}


def clean_label(label: str) -> str:
    label = re.sub(r"\b(note|notes)\b.*$", "", label, flags=re.I).replace("’", "'")
    return re.sub(r"[^A-Za-z()/' ]", " ", label).strip()


# A company's own version of a figure, not the accounts'.
_NOT_STATUTORY = re.compile(r"underlying|adjust|excluding|before\s*tax(ation)?\s*and\b", re.I)


# Bad debts, under the names banks give the line.
_BAD_DEBTS = re.compile(r"impairment|(credit|loan) loss|bad (and doubtful )?debts?", re.I)


# A profit and loss account with a discontinued operation prints the profit from continuing
# operations, the discontinued result and then the whole period's profit.
_DISCONTINUED = re.compile(r"dis\s*continu", re.I)
_CONTINUING = re.compile(r"(?<!dis)(?<!dis )continu(ing|ed)", re.I)
# Where the profit and loss account ends: what follows repeats its labels over other figures.
_PAST_PROFIT = re.compile(r"comprehensive|per\s*(ordinary\s*)?share|earnings", re.I)


def _only_discontinued(label: str) -> bool:
    return bool(_DISCONTINUED.search(label)) and not _CONTINUING.search(label)


def _below(table: Table, row: Row) -> list[Row]:
    """The rows under `row`, as far as the end of the profit and loss account."""
    out = []
    for r in sorted((r for r in table.rows if r.y > row.y), key=lambda r: r.y):
        if _PAST_PROFIT.search(r.label):
            break
        out.append(r)
    return out


def _discontinued_rows(rows: list[Row]) -> list[Row]:
    """The rows holding a discontinued operation's result. Its label may be on the line above
    the figures, as a heading or the first half of a wrapped label."""
    return [r for above, r in zip([None, *rows], rows, strict=False) if r.values and (
        _only_discontinued(r.label)
        or (above is not None and not above.values and _only_discontinued(above.label)))]


def _whole_period_first(table: Table, rows: list[Row]) -> list[Row]:
    """`rows` (profit after tax, best first) with the whole period's line put first, where a
    discontinued operation comes between the first of them and it."""
    if not rows:
        return rows
    below = _below(table, rows[0])
    start = next((i for i, r in enumerate(below) if _DISCONTINUED.search(r.label)), None)
    if start is None:
        return rows
    split = _discontinued_rows(below)
    whole = [r for r in below[start:] if any(r is c for c in rows) and not any(r is d for d in split)
             and not (_CONTINUING.search(r.label) and not _DISCONTINUED.search(r.label))
             and not re.search(r"retained|minority|non\s*controlling", r.label, re.I)]
    if not whole:
        return rows
    # The last one: under a "Discontinued operations" heading a plain "Loss for the year" may
    # come first. "Attributable to owners" lines only where there is no total.
    best = ([r for r in whole if not re.search("attributable", r.label, re.I)] or whole)[-1]
    return [best, *(r for r in rows if r is not best)]


def pick(table: Table, figure: str) -> list[Row]:
    """Rows whose label matches, best pattern first, top of page first."""
    hits = []
    for rank, pattern in enumerate(LABELS[figure]):
        for row in table.rows:
            label = clean_label(row.label)
            if row.values and pattern.search(label) and not _NOT_STATUTORY.search(label):
                if figure == "profit_after_tax" and _only_discontinued(label):
                    continue  # one part of the year's profit
                if figure == "profit_before_tax" and re.search(r"policy\s*holder", label, re.I):
                    continue  # includes policyholders' tax, yet still adds up with the total tax
                if figure == "total_income" and re.search(r"operating\s*income", label, re.I) \
                        and not re.search("total", label, re.I) \
                        and any(r.y < row.y and _BAD_DEBTS.search(r.label) for r in table.rows):
                    continue  # after bad debts have come off: not the top line
                if figure == "turnover" and re.match(r"sales of\b", label, re.I) \
                        and any(r.values and re.match(r"total\s*(turnover|revenue)", clean_label(r.label), re.I)
                                for r in table.rows):
                    continue  # one kind of sale, under a "Revenue" heading with its own total
                hits.append((rank, row.y, row))
    hits.sort(key=lambda h: (h[0], h[1]))
    out: list[Row] = []
    for _, _, row in hits:  # a row matched by two patterns counts once
        if not any(row is r for r in out):
            out.append(row)
    return _whole_period_first(table, out) if figure == "profit_after_tax" else out


@dataclass
class Figure:
    name: str
    year: str
    value: float | None
    raw: str
    checks: list[str] = field(default_factory=list)  # identities it passed
    failed: list[str] = field(default_factory=list)
    unsure: bool = False  # may be from the wrong column: no check can clear this
    unit_stated: bool = False  # its page's column headings state the unit used
    unit_doubt: bool = False  # the statements' units differ and this page's headings don't say
    lost_point: bool = False  # a whole number in a table of millions printed to one decimal place
    unit: str | None = None  # the unit its page was read in
    calculated: bool = False  # no line prints it: added up from the statement's rows


def scale_of(unit: str | None) -> float:
    return {"units": 1, "thousands": 1e3, "millions": 1e6, "billions": 1e9}.get(unit or "", float("nan"))


def close(a: float, b: float, unit_decimals: int = 1) -> bool:
    """Equal allowing for rounding in the last printed digit."""
    tol = 1.0 if unit_decimals == 0 else 10 ** -unit_decimals * 1.01
    return abs(a - b) <= tol + 1e-9


def figures_from(tables: dict[str, Table]) -> dict[tuple[str, str], Figure]:
    """{(figure, year): Figure} in pounds, for every column of each statement, with checks."""
    out: dict[tuple[str, str], Figure] = {}
    known = [t.unit for t in tables.values() if t.unit]
    for t in tables.values():
        if t.unit is None and known:
            t.unit = max(set(known), key=known.count)  # the statements share one unit
    # A wrong unit scales every row alike, so no arithmetic sees it. Statements of one filing
    # nearly always share a unit: where they don't, believe only what a page's headings say.
    units_differ = len(set(known)) > 1
    for name, statement in STATEMENT_OF.items():
        table = tables.get(statement)
        if table is None:
            continue
        rows = pick(table, name)
        calculated = not rows
        if calculated:
            found = _worked_out(table, name)
        else:
            found = [(col, value, raw) for col, (value, _, raw) in sorted(rows[0].values.items())]
        scale = scale_of(table.unit)
        slots = slot_of(table)
        # Group and company columns side by side, or cash flow sub-columns: the leftmost
        # column holding a value wins (group before company).
        for col, value, raw in found:
            slot = slots.get(table.columns[col][1])
            if slot and (name, slot) not in out:
                doubt = units_differ and not table.unit_stated
                lost = bool(rows) and col in rows[0].lost_point
                out[(name, slot)] = Figure(name, slot, value * scale, raw,
                                           unsure=table.unsure or doubt or lost,
                                           unit_stated=table.unit_stated, unit_doubt=doubt,
                                           lost_point=lost, unit=table.unit, calculated=calculated)
                if calculated:
                    out[(name, slot)].checks.append(_CALCULATED_CHECK[name])
    _check(tables, out)
    _doubt_continuing(tables, out)
    return out


def _doubt_continuing(tables: dict[str, Table], figs: dict[tuple[str, str], Figure]) -> None:
    """A continuing operations line, with a discontinued result under it and no line for the
    whole period read: it isn't the year's profit, whatever adds up to it."""
    pl = tables.get("pl")
    rows = pick(pl, "profit_after_tax") if pl is not None else []
    if not rows or not _CONTINUING.search(rows[0].label) or _DISCONTINUED.search(rows[0].label):
        return
    for r in _discontinued_rows(_below(pl, rows[0])):
        for year in ("cur", "prior"):
            if ("profit_after_tax", year) in figs and _value(pl, r, year):
                figs[("profit_after_tax", year)].unsure = True


_CALCULATED_CHECK = {"total_income": "calculated income less charges = profit before tax",
                     "net_assets": "liabilities and capital add up to total assets"}


def _worked_out(table: Table, name: str) -> list[tuple[int, float, str]]:
    """[(column, value, value as text)] for a figure a statutory format doesn't print."""
    from .scan_statutory import total_equity, total_income  # it imports this module

    add_up = {"total_income": total_income, "net_assets": total_equity}.get(name)
    if add_up is None:
        return []
    found = []
    for col in range(len(table.columns)):
        result = add_up(table, col)
        if result is not None:
            found.append((col, result[0], f"{result[0]:,.{result[1]}f}"))
    return found


def slot_of(table: Table) -> dict[str, str]:
    """Column label -> 'cur' or 'prior' (labels are already periods)."""
    return {"cur": "cur", "prior": "prior"}


def _value(table: Table, row: Row, slot: str) -> float | None:
    """The row's value in the 'cur' or 'prior' column (leftmost if repeated)."""
    slots = slot_of(table)
    for col, (v, _, _) in sorted(row.values.items()):
        if slots.get(table.columns[col][1]) == slot:
            return v
    return None


def _check_sofa(sofa: Table, figs: dict[tuple[str, str], Figure], year: str) -> None:
    from .scan_sofa import net_of_rows  # it imports this module

    col = next((i for i, (_, name) in enumerate(sofa.columns) if name == year), None)
    for name in ("charity_income", "charity_net_income"):
        if col is None or (name, year) not in figs:
            continue
        row = next(r for r in pick(sofa, name) if col in r.values)
        if col in row.funds:
            if row.funds[col]:
                figs[(name, year)].checks.append("fund columns add up to the total")
            else:
                figs[(name, year)].failed.append("fund columns don't add up to the total")
    if col is None or ("charity_net_income", year) not in figs:
        return
    net = next(r for r in pick(sofa, "charity_net_income") if col in r.values)
    expected = net_of_rows(sofa.rows, net, col)
    if not expected:
        return
    value, decimals, _ = net.values[col]
    if any(close(e, value, decimals) for e in expected):
        for name in ("charity_income", "charity_net_income"):
            if (name, year) in figs:
                figs[(name, year)].checks.append("income - expenditure = net income")
    else:
        figs[("charity_net_income", year)].failed.append("income - expenditure != net income")


def _check(tables: dict[str, Table], figs: dict[tuple[str, str], Figure]) -> None:
    bs, pl, sofa = tables.get("bs"), tables.get("pl"), tables.get("sofa")
    years = {y for (_, y) in figs}
    for year in years:
        if sofa is not None:
            _check_sofa(sofa, figs, year)
        # Net assets must equal total equity (two different rows on the balance sheet).
        if bs is not None and ("net_assets", year) in figs:
            na = pick(bs, "net_assets")
            vals = [_value(bs, r, year) for r in na]
            vals = [v for v in vals if v is not None]
            f = figs[("net_assets", year)]
            if len(vals) >= 2:
                if any(close(vals[0], v) for v in vals[1:]):
                    f.checks.append("net assets = total equity")
                else:
                    f.failed.append("net assets != total equity")
        # Profit before tax + tax (+ any discontinued operation) = profit for the year.
        if pl is not None and ("profit_before_tax", year) in figs and ("profit_after_tax", year) in figs:
            tax_rows = [r for r in pl.rows if re.search(r"\btax(ation)?\b", r.label, re.I)
                        and not re.search(r"before|after", r.label, re.I)
                        and not _only_discontinued(r.label)]
            pbt_row, pat_row = pick(pl, "profit_before_tax")[0], pick(pl, "profit_after_tax")[0]
            pbt, pat = _value(pl, pbt_row, year), _value(pl, pat_row, year)
            between = [r for r in sorted(pl.rows, key=lambda r: r.y) if pbt_row.y < r.y < pat_row.y]
            discontinued = sum(_value(pl, r, year) or 0.0 for r in _discontinued_rows(between))
            for tr in tax_rows:
                tax = _value(pl, tr, year)
                if None not in (pbt, pat, tax) and tr.y > pbt_row.y and \
                        (close(pbt + tax + discontinued, pat) or close(pbt - tax + discontinued, pat)):
                    figs[("profit_before_tax", year)].checks.append("PBT + tax = PAT")
                    figs[("profit_after_tax", year)].checks.append("PBT + tax = PAT")
                    break
        # The rows between a figure and the previous subtotal add up to it: look for any
        # contiguous run of rows directly above the figure that sums to it.
        for name, table in (("profit_before_tax", pl), ("operating_profit", pl), ("net_assets", bs)):
            if table is None or (name, year) not in figs or figs[(name, year)].calculated:
                continue
            target_row = pick(table, name)[0]
            target = _value(table, target_row, year)
            above = [r for r in table.rows if r.y < target_row.y and _value(table, r, year) is not None]
            total = 0.0
            for r in reversed(above[-25:]):
                total += _value(table, r, year)
                if len(above) > 1 and r is not above[-1] and target is not None and close(total, target):
                    figs[(name, year)].checks.append("rows above sum to it")
                    break
        # Cash on the balance sheet = closing cash in the cash flow statement (they can
        # differ by overdrafts, so a mismatch is not a failure).
        cf = tables.get("cf")
        if cf is not None and ("cash", year) in figs:
            closing = [r for r in cf.rows if re.search(r"cash.{0,40}(at|end of).{0,10}(end|close|\d{1,2} \w+ \d{4})",
                                                         r.label, re.I)]
            for r in closing:
                v = _value(cf, r, year)
                s = scale_of(cf.unit)
                if v is not None and abs(v * s - figs[("cash", year)].value) <= 0.11 * s:
                    figs[("cash", year)].checks.append("= closing cash in cash flow statement")
                    break
        # Turnover: gross profit = turnover + cost of sales (when both rows exist).
        if pl is not None and ("turnover", year) in figs:
            t_row = pick(pl, "turnover")[0]
            turnover = _value(pl, t_row, year)
            cos = next((r for r in pl.rows if re.search(r"cost of sales", r.label, re.I)), None)
            gp = next((r for r in pl.rows if re.search(r"^gross (profit|loss)", clean_label(r.label), re.I)), None)
            if cos is not None and gp is not None:
                c, g = _value(pl, cos, year), _value(pl, gp, year)
                if None not in (turnover, c, g):
                    if close(turnover + c, g) or close(turnover - abs(c), g):
                        figs[("turnover", year)].checks.append("turnover - cost of sales = gross profit")
                    else:
                        figs[("turnover", year)].failed.append("turnover - cost of sales != gross profit")
