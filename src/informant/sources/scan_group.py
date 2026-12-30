"""Whose statement is on a page: the group's, or the parent company's own?

Group accounts print two balance sheets: the group's, beside its income statement and cash
flow statement, and the parent company's, usually after all the group's notes. Both add up, and
next year's accounts repeat both, so no arithmetic can tell that the wrong one was read.
"""

from __future__ import annotations

import re

_SHEET = r"(balance sheet|statements? of financial posi)"
_ANY = r"(balance sheet|statements? of|income statement|profit and loss|cash ?flow)"
_WHO = r"(company|parent|charity|society|association|trust)"
# "Company balance sheet", "Parent Company Statement of Financial Position", "Balance sheet of the
# company". Not "The Foo Company Limited balance sheet": the word must touch the heading.
_COMPANY_HEADING = re.compile(
    rf"\b{_WHO}['’]?s?( only)?[\s:–—-]*{_ANY}"
    rf"|{_SHEET}\w*[\s:–—(-]*(of |for )?(the )?(parent|company|charity)\b(?! (number|no|reg|limited|ltd))", re.I)
# Nor is "Foo Group Limited balance sheet" the group's: that is only a name. "Consolidated and Society
# balance sheets" (or Academy Trust, LLP...) is one page with columns for both.
_GROUP_HEADING = re.compile(rf"\b(consolidated|group)['’]?s?(\W+(and|&)\W+((?!limited|ltd|plc)\w+\W+){{0,3}}(?!limited|ltd|plc)\w+)?['’]?s?[\s:–—-]*{_ANY}"
                            rf"|{_ANY}[\w ]*[\s:–—(-]*((of|for) the group\b|consolidated\b)", re.I)
# Said on or under the company's own balance sheet: it needn't print its own profit and loss account.
_EXEMPTION = re.compile(
    r"\bsection 408\b|\bs\.? ?408\b"
    r"|not (presented|published|included|prepared|disclosed) (its own|a separate|an individual|a company)"
    # "The loss of the Company for the year was...", but not "attributable to owners of the Company"
    # nor "approved on behalf of the Company".
    r"|(profit|loss|deficit|surplus)\b((?!attributable|owners|holders|members|behalf)[^.]){0,80}"
    r"\b(of|for|in) the (parent )?company\b", re.I)

_SHEET_HEADING = re.compile(_SHEET, re.I)
# A page margin may name another statement ("Consolidated Statement of Financial Activities"), so
# away from a balance sheet's own heading only words touching "balance sheet" count.
_SHEET_OWNER = [(who, re.compile(p.pattern.replace(_ANY, _SHEET).replace(r"[\w ]*", ""), re.I))
                for who, p in (("group", _GROUP_HEADING), ("company", _COMPANY_HEADING))]
# A charity's balance sheet ends with "Funds of the Group" or "Funds of the Charity".
_FUNDS = re.compile(r"^\W*funds of the (group|charity|company|trust|society|association)\b", re.I | re.M)


def _top(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if line.strip()][:12]


def both_in_columns(text: str) -> bool:
    """One table with a Group and a Company column: scan_spread.group_pair picks the column."""
    return any(re.search(r"\b(group|consolidated)\b", line, re.I) and re.search(r"\b(company|parent)\b", line, re.I)
               and len(line) < 60 for line in _top(text))


def says_group(heading: str) -> bool:
    return bool(_GROUP_HEADING.search(heading))


def page_owner(heading: str, text: str) -> str | None:
    """"group", "company", or None where the page doesn't say. For use in group accounts."""
    top = " ".join(_top(text)[:6])  # headings wrap: "Company" above "Balance sheet"
    anywhere = [("group", _GROUP_HEADING), ("company", _COMPANY_HEADING)]
    is_sheet = bool(_SHEET_HEADING.search(heading))
    for where, patterns in ((heading, anywhere), (top, _SHEET_OWNER if is_sheet else anywhere)):
        for who, pattern in patterns:
            if pattern.search(where):
                return who
    if is_sheet and (funds := {w.lower() == "group" for w in _FUNDS.findall(text)}):
        return "group" if True in funds else "company"
    if both_in_columns(text):
        return "group"
    return "company" if is_sheet and _EXEMPTION.search(text) else None


# Spaces are optional: a quick read runs small print together ("Non-currentassets").
_SHEET_ROWS = [re.compile(p.replace(" ", r"\s*"), re.I) for p in (
    r"^\W*(total )?current assets", r"^\W*(total )?(non-?current|fixed) assets", r"^\W*(total )?current liabilities",
    r"^\W*total assets\b", r"^\W*(total )?(non-?current|total) liabilities", r"^\W*creditors\b",
    r"^\W*net (assets|liabilities|current)", r"^\W*(total equity|share(holders\W* funds| capital))")]


def looks_like_balance_sheet(text: str) -> bool:
    """A balance sheet by its rows, for a page whose heading the OCR lost. Measured on group
    filings: most real sheets had 5 to 7 of these 8 rows; a segment note can have 4."""
    lines = text.splitlines()
    return sum(any(row.search(line) for line in lines) for row in _SHEET_ROWS) >= 5
