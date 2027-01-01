"""Text of a company's accounts when Companies House has no machine-readable copy.

Large companies (groups, PLCs, banks) file accounts that Companies House stores as
scanned images, so there are no tagged figures to read. Two ways to get the text:

  1. The company's own annual report: a text-based PDF on its website or investor
     site. Found through Wikipedia references, crawled pages, investor and
     annual-report pages one link away, and the sitemap. A candidate is accepted
     only if its text names the company and the exact accounts date.
  2. OCR of the Companies House scan (needs Tesseract installed). A fast, reduced-size
     pass over every page finds the financial statements; only those pages are then
     read at higher resolution.

Either way, only the pages that matter are kept (statements, employees, principal
activities, auditor, ultimate controlling party, group accounts parents, substantial
shareholdings), ready
for the LLM step in llm/accounts.py.
"""

from __future__ import annotations

import io
import logging
import os
import re
import shutil
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date
from urllib.parse import urlparse

import httpx

from .columns import read_in_columns
from .companies_house.accounts import is_accounts_filing
from .companies_house.client import CompaniesHouseClient, CompaniesHouseError
from .companies_house.mapping import filing_document_url
from .donations import political_statement
from .esef import MAX_ZIP_BYTES, ZIP, EsefError, is_xhtml, page_texts, report_xhtml
from .group_note import PATTERN as GROUP_NOTE
from .httpsafe import get_capped, safe_client
from .parent_statement import find_statements
from .website.extract import core_name, site_host

PDF = "application/pdf"
IXBRL = "application/xhtml+xml"
MAX_PDF_BYTES = 100_000_000  # annual reports with photos run to 60 MB (Monzo 2026: 59 MB)
MAX_CANDIDATES = 3  # annual-report PDFs downloaded and checked per company
MAX_HOPS = 6  # annual-report, investor and corporate pages followed to find the PDF
QUICK_OCR_WIDTH = 1200  # pixels: enough to find headings
FULL_OCR_WIDTH = 2000  # pixels: for the pages whose figures are read
NATIVE_OCR_WIDTH = 100_000  # wider than any scan, so never shrunk: for text that will be quoted

_PDF_LINK = re.compile(r"\.pdf(\?|#|$)", re.I)
_REPORT_WORDS = re.compile(
    r"annual[\s_-]*report|report[\s_-]*(and|&)[\s_-]*accounts|annual[\s_-]*accounts|"
    r"financial[\s_-]*statements|(^|[^a-z])ar[\s_-]?(19|20)?\d\d([^0-9]|$)", re.I)
_NOT_REPORT = re.compile(
    r"pillar[\s_-]*3|pay[\s_-]*gap|modern[\s_-]*slavery|interim|half[\s_-]*year|h1|q[1-4]|"
    r"allergen|nutrition|sustainability|esg|tcfd|presentation|slides|notice[\s_-]*of|"
    r"agm|proxy|policy|terms|gender|tax[\s_-]*strategy|factsheet|brochure|menu", re.I)
_INVESTOR_PAGE = re.compile(r"investor|corporate|annual[\s_-]*report|results|reports|financial|plc",
                            re.I)
_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August",
           "September", "October", "November", "December"]


@dataclass
class PdfPage:
    number: int  # 1-based page in the document
    text: str
    topics: list[str] = field(default_factory=list)  # why it was chosen


@dataclass
class AccountsDocument:
    method: str  # "annual_report" (text PDF) or "ocr" (scanned Companies House filing)
    url: str
    made_up: date | None
    filed_on: str | None
    total_pages: int
    pages: list[PdfPage]
    notes: list[str] = field(default_factory=list)
    political_statement: str | None = None  # what it says about political donations
    # Sentences naming an ultimate parent; None when no text was read.
    parent_statements: list[dict] | None = None


def _parent_statements(texts: list[str]) -> list[dict]:
    return [s.as_dict() for s in find_statements("\n".join(texts))]


# --- the latest accounts filing ------------------------------------------------------


def latest_accounts_filing(client: CompaniesHouseClient, number: str) -> dict | None:
    for item in client.filing_history(number, limit=12, category="accounts"):
        if is_accounts_filing(item):
            return item
    return None


def made_up_date(item: dict) -> date | None:
    value = (item.get("description_values") or {}).get("made_up_date") or ""
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def date_forms(d: date) -> list[str]:
    """Ways an annual report writes its year-end date."""
    month = _MONTHS[d.month - 1]
    return [f"{d.day} {month} {d.year}", f"{d.day} {month[:3]} {d.year}",
            f"{d.day:02d} {month} {d.year}", f"{month} {d.day}, {d.year}",
            f"{d.day:02d}/{d.month:02d}/{d.year}", d.isoformat()]


# --- page selection --------------------------------------------------------------------

# topic -> (heading patterns, needs figures on the page)
TOPICS: dict[str, tuple[re.Pattern[str], bool]] = {
    "income_statement": (re.compile(
        r"(consolidated |group )?(income statement|profit and loss account|statement of "
        r"(comprehensive income|profit or loss))", re.I), True),
    "balance_sheet": (re.compile(
        r"(consolidated |group )?(balance sheet|statement of financial position)", re.I), True),
    "cash_flow": (re.compile(r"(cash flow statement|statement of cash flows)", re.I), True),
    "highlights": (re.compile(r"(financial highlights|key performance indicators|at a glance|"
                              r"financial review)", re.I), True),
    "employees": (re.compile(r"average (monthly )?number of (persons |people )?employ", re.I), False),
    "activities": (re.compile(r"principal activit", re.I), False),
    "shareholders": (re.compile(r"(substantial|significant|major) (share)?holdings?|"
                                r"interests in (voting rights|shares)|major shareholders", re.I), False),
    "parent": (re.compile(r"ultimate (parent|controlling party|holding company)", re.I), False),
    # The note naming the parent(s) whose group accounts include the company. It is running
    # text near the back, usually with no heading of its own.
    "group_parent": (GROUP_NOTE, False),
    "auditor": (re.compile(r"independent auditor['’]?s?['’]? report", re.I), False),  # auditor('s|s') report
    # Where a report says what is particular to the company, in its own terms.
    "strategy": (re.compile(r"(our strategy|business model|strategic report|review of the business|"
                            r"business review)", re.I), False),
    "risks": (re.compile(r"principal risks( and uncertainties)?", re.I), False),
    "outlook": (re.compile(r"(outlook|future developments|post balance sheet events|"
                           r"events after the (reporting|balance sheet) (period|date))", re.I), False),
}
FIGURE_TOPICS = ("income_statement", "balance_sheet", "cash_flow", "highlights")
# Topics often mentioned in passing ("engagement with major shareholders"): need a heading.
TITLE_TOPICS = ("shareholders", "parent", "strategy", "risks", "outlook")
GROUP_PARENT_PAGES = 2  # the note can run overleaf, and other pages mention group accounts
_SMALLEST_LARGEST = re.compile(r"\b(smallest|largest)\b", re.I)
_NUMBER = re.compile(r"\(?\d{1,3}(?:[,\s]\d{3})+(?:\.\d+)?\)?|\(?\d+\.\d+\)?|\(?\d{3,}\)?")


def _figures(text: str) -> int:
    return len(_NUMBER.findall(text))


def _title_line(text: str, pattern: re.Pattern[str]) -> str | None:
    """The line where the pattern appears as a heading: it starts the line (after an
    optional note number), the line is short, and it doesn't read as part of a sentence
    ("...recognised in the income statement.", "Statement of income below:")."""
    for raw in text.splitlines():
        line = re.sub(r"^\s*(\d{1,3}[.)]?\s+)?", "", raw).strip()
        m = pattern.search(line)
        if not m or m.start() > 3 or len(line) > len(m.group(0)) + 25:
            continue
        if line.endswith((".", ":", ",", ";")) or re.search(r"\b(the|our|in|per|of)\s*$", line[:m.start()], re.I):
            continue
        return line
    return None


def _title_hit(text: str, pattern: re.Pattern[str]) -> bool:
    return _title_line(text, pattern) is not None


def _looks_like_contents(text: str) -> bool:
    """A contents page names every statement next to a page number."""
    # group_parent is left out: it is a sentence in a note, never a line of a contents list.
    # The auditor's report counts only on a short line of its own: ordinary pages refer to it.
    hits = sum(1 for topic, (pattern, _) in TOPICS.items()
               if topic != "group_parent"
               and (_title_hit(text, pattern) if topic == "auditor" else pattern.search(text)))
    return hits >= 4 and _figures(text) < 60


def _group_parent_pages(texts: list[str]) -> list[int]:
    """The likeliest pages for the parent note: those saying "smallest" or "largest" first,
    then the later ones (the note sits near the end of the accounts)."""
    pattern = TOPICS["group_parent"][0]
    found = [i for i, text in enumerate(texts)
             if text and pattern.search(text) and not _is_contents(text)]
    found.sort(key=lambda i: (len(_SMALLEST_LARGEST.findall(texts[i])), i), reverse=True)
    return found[:GROUP_PARENT_PAGES]


def select_pages(texts: list[str], *, figure_pages: int = 6, other_pages: int = 11) -> list[PdfPage]:
    """Pick the pages worth reading: the best page for each financial statement (a
    heading plus plenty of figures), and the pages that mention employees, activities,
    shareholders, the parent (and whose group accounts include the company) and the
    auditor."""
    chosen: dict[int, PdfPage] = {}
    for topic, (pattern, needs_figures) in TOPICS.items():
        if topic == "group_parent":
            for i in _group_parent_pages(texts):
                chosen.setdefault(i, PdfPage(number=i + 1, text=texts[i])).topics.append(topic)
            continue
        best: tuple[float, int] | None = None
        for i, text in enumerate(texts):
            if not text or not pattern.search(text):
                continue
            if topic == "auditor":
                # The opinion names every statement, so it can look like a contents page; what
                # it says tells them apart. A titled contents page is never the report.
                if _is_contents(text) or (_looks_like_contents(text) and not _AUDIT_BODY.search(text)):
                    continue
            elif _looks_like_contents(text):
                continue
            if (needs_figures or topic in TITLE_TOPICS) and not _title_hit(text, pattern):
                continue
            score = float(_figures(text)) if needs_figures else 1.0 / (1 + i) + len(pattern.findall(text))
            if needs_figures and score < 15:
                continue  # a heading with no table under it
            title = _title_line(text, pattern) or ""
            if needs_figures and re.search(r"consolidated|group", title, re.I):
                score *= 2  # the group's primary statement, not a note or a company-only one
            if best is None or score > best[0]:
                best = (score, i)
        if best is not None:
            page = chosen.setdefault(best[1], PdfPage(number=best[1] + 1, text=texts[best[1]]))
            page.topics.append(topic)

    figures = [p for p in chosen.values() if set(p.topics) & set(FIGURE_TOPICS)]
    others = [p for p in chosen.values() if not set(p.topics) & set(FIGURE_TOPICS)]
    keep = sorted(figures, key=lambda p: p.number)[:figure_pages] + \
        sorted(others, key=lambda p: p.number)[:other_pages]
    return sorted(keep, key=lambda p: p.number)


# --- the company's own explanation of its results --------------------------------------
#
# Cutting out the strategic report exactly is fragile (numbered sections inside it, missing from
# the contents list, odd section names), so take every page before the auditor's report, plus the
# turnover or segment note. Only a long glossy report is cut finer: to the strategic report, plus
# the chairman's, chief executive's and financial reviews wherever they are. Used by
# sources/reasons.py.

LONG_FRONT = 40  # pages: above this, cut down
MAX_NOTE_PAGES = 4
MIN_APPROVAL_PAGE = 10  # an "approved" sentence before this is only talking about the report
MAX_SECTION_GAP = 2  # untitled pages bridged between two titled pages of one section

_APOSTROPHE = r"\s*['’‘`´]?\s*"
# "Independent auditor's report", also "... to the members of X Limited" and "Report of the
# independent auditors". Nothing else may follow: "...report on page 90" is a cross-reference.
_AUDIT_HEADING = re.compile(
    rf"([\w&]+(\s+[\w&]+){{0,2}}\s+llp{_APOSTROPHE}s?\s+)?"  # "KPMG LLP's Independent ..."
    rf"(independent\s+auditor{_APOSTROPHE}s?{_APOSTROPHE}report|report\s+of\s+the\s+independent\s+auditors?)"
    r"(\s+to(\s+the)?(\s+(members?|shareholders?|trustees?)\b.*)?|\s*\(continued\))?", re.I)  # "to the" may wrap
# What an auditor's report says on its first page: tells it from a list of sections.
_AUDIT_BODY = re.compile(r"\bwe\s+have\s+audited\b|\bin\s+our\s+opinion\b|\bbasis\s+for\s+(our\s+)?opinion\b", re.I)
_STRATEGIC_HEADING = re.compile(
    r"(group\s+)?strategic\s+report(\s*\(continued\)|\s+for\s+the\s+.*|\s*[-–—~:]\s*.*)?", re.I)
_NEXT_SECTION_HEADING = re.compile(
    rf"((directors{_APOSTROPHE}report|report\s+of\s+the\s+directors)(\s+for\s+the\s+.*)?|"
    r"(corporate\s+)?governance(\s+(report|overview))?)", re.I)
# Glossy reports print these as navigation tabs across the top of every page.
_NAV_TABS = re.compile(r"strategic\s*report|financial\s+statements", re.I)
_STRATEGIC_APPROVED = re.compile(
    r"\bstrategic\s+report\b[^.]{0,120}?(?<![a-z])(was|were|has\s+been)\s+(reviewed\s+and\s+)?approved\b[^.]{0,60}?\b(board|directors)\b",
    re.I)
# Tabs that sit beside "Strategic report" in such a row.
_OTHER_TABS = re.compile(r"governance|financial\s+statements|other\s+information|directors['’]?\s*report", re.I)
# The sections outside the strategic report's own pages that explain the results.
_CHAIR = r"(chairman|chairwoman|chairperson|chair)"
_CHIEF = r"(chief\s+executive(\s+officer)?|ceo)"
_FINANCE = r"(chief\s+financial\s+officer|cfo|finance\s+director)"
_OWN = rf"{_APOSTROPHE}s?{_APOSTROPHE}"
_TAIL = r"(\s*\(?cont\w*\)?|\s+section\s+\d+)?"  # OCR reads "continued" many ways
_REVIEW = r"(statement|review|report|letter)"
_SECTIONS = tuple(re.compile(rf"(?:{p}){_TAIL}", re.I) for p in (
    rf"(executive\s+)?{_CHAIR}{_OWN}(and\s+{_CHIEF}{_OWN})?{_REVIEW}|letter\s+from\s+the\s+{_CHAIR}",
    rf"(group\s+)?{_CHIEF}{_OWN}{_REVIEW}|letter\s+from\s+the\s+{_CHIEF}",
    rf"(group\s+)?((financial|finance)\s+review|{_FINANCE}{_OWN}{_REVIEW})",
))
_NOTE_HEADING = re.compile(
    r"((analysis\s+of\s+)?(group\s+)?(turnover|revenue)(\s+(and|&)\s+(segment(al)?\s+\w+|"
    r"(operating\s+)?(profit|loss)\b.*|operating\s+costs))?|"
    r"(turnover|revenue)\s+from\s+contracts\s+with\s+customers|disaggregation\s+of\s+revenue(\s+from\s+contracts\s+with\s+customers)?|"
    r"segment(al)?\s+(analysis|information|reporting)|(operating|business)\s+segments)"
    r"(\s*\(?cont\w*\)?)?[\s_.]*", re.I)  # OCR leaves specks after a heading
_APPROVAL = re.compile(r"approved\b.{0,60}?\bby\s+(the\s+)?(board|directors)\b|\bapproved\s+by\s+and\s+signed\b",
                       re.I | re.S)
_SIGNED = re.compile(r"signed\b.{0,40}?\bon\s+(its|their|the\s+board[^\n]{0,10}?)\s*behalf|by\s+order\s+of\s+the\s+board|"
                     r"signed\s+on\s+behalf\s+of\s+the\s+(board|directors)", re.I | re.S)
_AMOUNT = re.compile(r"\d{1,3}(,\d{3})+|\b\d+\.\d\b")
_SECTION_NUMBER = re.compile(r"^\s*\d{1,2}(\.\d{1,2})+\.?\s+(?=[A-Za-z])")  # "2.6 Cost of sales"
# A note heading's number, including a "1." that OCR read as a letter ("L.Revenue").
_NOTE_NUMBER = re.compile(r"^[\s|_]*(\d{1,2}(\.\d{1,2})*[.,):]?|[LlI]\s*[.,])\s*(?=[A-Za-z])")
# Pages that reuse the note's headings without being it, told by a line near the top.
_NOT_NOTE_PAGE = re.compile(
    r"^[\W\d_]*(glossary|alternative\s+performance\s+measures|independent\s+auditor|"
    r"(group\s+)?(financial\s+record|(five|5|ten|10)[\s-]+year\s+(financial\s+)?(record|summary|history|review)))",
    re.I)
# A note with no table that still answers the question: one business, one market, or won't say.
_NOT_SPLIT = re.compile(
    r"seriously\s+prejudicial|not\s+been\s+disclosed|"
    r"(one|single)\s+((reportable|operating)\s+)*((class\s+of\s+)?business|segment|activity|class)|(whole|all)\s+of\s+the\s+(company's\s+)?turnover|all\s+(the\s+)?(turnover|revenue)\s+(arose|arises|is)",
    re.I)


def _heading_at(text: str, pattern: re.Pattern[str]) -> int | None:
    """Index, among the non-blank lines, of a line that is this heading and nothing else
    (after an optional section number)."""
    for i, raw in enumerate(line for line in text.splitlines() if line.strip()):
        line = re.sub(r"^\s*(\d{1,3}([.,]\d{1,2})*[.,):]?\s+)?", "", raw).strip(" \t|_—–-")
        if pattern.fullmatch(line):
            return i
    return None


def _is_contents(text: str) -> bool:
    lines = [line.strip().lower() for line in text.splitlines() if line.strip()]
    return any(line in ("contents", "table of contents", "index") for line in lines[:8])


def _auditor_page(texts: list[str]) -> int | None:
    for i, text in enumerate(texts):
        # No "lists many statements, so it's a contents page" test here: the auditor's opinion
        # names every statement too. The body test below is what rules contents pages out.
        if _is_contents(text) or _heading_at(text, _AUDIT_HEADING) is None:
            continue
        # The body may start overleaf when the heading has a page to itself.
        if _AUDIT_BODY.search(" ".join(texts[i:i + 2])):
            return i
        # OCR can lose the heading of the first page and read it only on the continuation.
        if i and _AUDIT_BODY.search(texts[i - 1]):
            return i - 1
    return None


def _statement_page(texts: list[str]) -> int | None:
    for i, text in enumerate(texts):
        if _is_contents(text) or _looks_like_contents(text) or _figures(text) < 15:
            continue
        if any(_title_hit(text, TOPICS[t][0]) for t in ("income_statement", "balance_sheet")):
            return i
    return None


def _near_top(text: str, pattern: re.Pattern[str]) -> bool:
    at = _heading_at(text, pattern)
    return at is not None and at < 10


def _is_tab(text: str) -> bool:
    """A "Strategic report" heading that is one of a row of tabs, printed on pages anywhere."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return any(len(line) < 70 and _OTHER_TABS.search(line) for line in lines[:6])


def _starts_next_section(text: str) -> bool:
    """A new section starts at the top of a page. "Governance" lower down, or under a
    "Strategic report" running header, is a subheading inside the report."""
    at = _heading_at(text, _NEXT_SECTION_HEADING)
    if at is None or at >= 6 or _heading_at(text, _STRATEGIC_HEADING) is not None:
        return False
    lines = [line for line in text.splitlines() if line.strip()]
    bare = lines[at].strip(" \t|_—–-").lower() == "governance"
    return not (bare and _NAV_TABS.search("\n".join(lines[:6])))  # else it's only a tab


def _strategic_report_span(texts: list[str], end: int) -> tuple[int, int] | None:
    """(first, one past last) page of the strategic report within texts[:end]."""
    # A heading is near the top: further down, "Strategic Report" is a wrapped mention of it.
    # A list of sections names the auditor's report too, even when OCR loses its "Contents" title.
    start = next((i for i in range(end) if not _is_contents(texts[i])
                  and _heading_at(texts[i], _AUDIT_HEADING) is None
                  and _near_top(texts[i], _STRATEGIC_HEADING)), None)
    # "The Strategic Report was approved by the Board" is the surest end, heading or not.
    approved = next((i for i in range(MIN_APPROVAL_PAGE - 1, end)
                     if _STRATEGIC_APPROVED.search(" ".join(texts[i].split()))), None)
    if start is None:
        return None if approved is None else (0, approved + 1)
    # A tab doesn't say where the report begins: keep from the front, and only look for its end.
    first = 0 if _is_tab(texts[start]) or (approved is not None and start > approved) else start
    if approved is not None:
        return first, approved + 1
    for i in range(start, end):
        if _APPROVAL.search(texts[i]) and _SIGNED.search(texts[i]):
            return first, i + 1
        if i > start and _starts_next_section(texts[i]):
            return first, i
    return first, end


def _titled_sections(text: str) -> tuple[set[int], set[int]]:
    """Which of _SECTIONS the page names on a line of their own: (near the top, anywhere).
    Large headings often break over two or three lines."""
    lines = [line for line in text.splitlines() if line.strip()]
    top: set[int] = set()
    anywhere: set[int] = set()
    for i in range(len(lines)):
        for size in (1, 2, 3):
            joined = re.sub(r"[.,]", "", " ".join(lines[i:i + size]))
            joined = re.sub(r"^[\W_]*(\d{1,3}\b[\W_]*)?|[\W_]+$", "", joined)
            for kind, pattern in enumerate(_SECTIONS):
                if pattern.fullmatch(joined):
                    anywhere.add(kind)
                    if i < 10:
                        top.add(kind)
    return top, anywhere


def _review_pages(texts: list[str], end: int) -> set[int]:
    """Pages of the chairman's and chief executive's statements and the financial review: those
    headed so, the untitled pages between them, and one after (where the section runs on)."""
    titled: list[list[int]] = [[] for _ in _SECTIONS]
    for i in range(end):
        top, anywhere = _titled_sections(texts[i])
        head = "\n".join([line for line in texts[i].splitlines() if line.strip()][:8]).lower()
        # A page naming two of them lists the sections; committee chairs write letters too.
        if len(anywhere) > 1 or _is_contents(texts[i]) or "committee" in head:
            continue
        for kind in top:
            titled[kind].append(i)
    pages: set[int] = set()
    for found in titled:
        for before, after in zip(found, found[1:], strict=False):
            if after - before <= MAX_SECTION_GAP + 1:
                pages.update(range(before, after))
        for i in found:
            pages.add(i)
            if i + 1 not in found and i + 1 < end:
                pages.add(i + 1)
    return pages


def _has_note_below(below: list[str]) -> bool:
    amounts = sum(1 for line in below if _AMOUNT.search(_SECTION_NUMBER.sub("", line)))
    return amounts >= 2 or bool(_NOT_SPLIT.search(" ".join(below)))


def _note_heading(line: str) -> tuple[bool, bool] | None:
    """(numbered, sure) if the line is a note heading. A bare "Revenue" or "Turnover" is not
    sure: it also heads accounting policies and rows of tables."""
    number = _NOTE_NUMBER.match(line)
    rest = line[number.end():] if number else line
    # A line starting in lower case is running text: "revenue and profit from these ..."
    if rest.lstrip(" \t|_")[:1].islower() or _heading_at(rest, _NOTE_HEADING) is None:
        return None
    bare = rest.strip(" \t|_.—–-").lower() in ("turnover", "revenue")
    return number is not None, number is not None or not bare


def _note_pages(texts: list[str], after: int) -> list[int]:
    """Pages with the turnover or segment note: the heading, with amounts (or a refusal to
    give them) under it, which leaves out the accounting policy of the same name. Numbered
    and "segment" headings are preferred to a bare "Revenue"."""
    sure: list[int] = []
    unsure: list[int] = []
    for i in range(after, len(texts)):
        lines = [line for line in texts[i].splitlines() if line.strip()]
        headings = [(k, kind) for k, line in enumerate(lines) if (kind := _note_heading(line))]
        if not headings or _is_contents(texts[i]):
            continue
        top = "\n".join(lines[:8])
        if any(_title_hit(top, TOPICS[t][0]) for t in ("income_statement", "balance_sheet")):
            continue  # "Turnover" as a line of the statement itself
        if any(_NOT_NOTE_PAGE.search(line) for line in lines[:8]):
            continue
        overleaf = texts[i + 1].splitlines() if i + 1 < len(texts) else []
        # The table may sit under a second heading, below the policy on the same page, or be
        # pushed to the next page by the text that introduces it.
        for k, (numbered, is_sure) in headings:
            here = _has_note_below(lines[k + 1:])
            if not here and not (numbered and _has_note_below(lines[k + 1:] + overleaf)):
                continue
            pages = sure if is_sure else unsure
            pages.append(i)
            if overleaf and (not here or k > len(lines) * 2 / 3):
                pages.append(i + 1)  # the table runs overleaf
    if not sure:
        return sorted(set(unsure))[:MAX_NOTE_PAGES]
    # A table running on may be headed only by its "Revenue" row.
    found = set(sure)
    for i in sorted(set(unsure)):
        if i - 1 in found:
            found.add(i)
    return sorted(found)[:MAX_NOTE_PAGES]


def narrative_pages(texts: list[str]) -> tuple[list[PdfPage], list[str]]:
    """The pages where a company explains its results, from the per-page text of a quick
    OCR pass: (pages, notes on anything that had to be guessed)."""
    notes: list[str] = []
    end = _auditor_page(texts)
    if end is None:
        end = _statement_page(texts)
        if end is not None:
            notes.append("no auditor's report found: took the pages before the first financial statement")
        else:
            end = len(texts)
            notes.append("no auditor's report or financial statement found: took the whole document")

    front: set[int] = set(range(end))
    if end > LONG_FRONT:
        span = _strategic_report_span(texts, end)
        if span is None:
            notes.append(f"long front part ({end} pages): found neither a 'Strategic report' heading "
                         "nor its approval, so kept it all")
        else:
            front = set(range(*span)) | _review_pages(texts, end)

    chosen = {i: PdfPage(i + 1, texts[i], ["narrative"]) for i in front}
    # Notes follow the statements. Some listed companies put the auditor's report after both.
    statements = _statement_page(texts)
    if statements is None:
        statements = end if end < len(texts) else 0
    else:
        # The first statement may be missed (no readable heading) and a later one found, past
        # the note; after the auditor's report is early enough.
        statements = min(statements, end)
    for i in _note_pages(texts, statements):
        chosen.setdefault(i, PdfPage(i + 1, texts[i])).topics.append("turnover_note")
    return [chosen[i] for i in sorted(chosen)], notes


# --- text PDFs ------------------------------------------------------------------------------


def pdf_page_texts(data: bytes) -> list[str]:
    from pypdf import PdfReader

    logging.getLogger("pypdf").setLevel(logging.ERROR)  # font and xref warnings are noise here
    try:
        reader = PdfReader(io.BytesIO(data))
        return [(page.extract_text() or "") for page in reader.pages]
    except Exception:  # damaged or encrypted PDFs: treat as unreadable
        return []


def has_text_layer(texts: list[str]) -> bool:
    return sum(len(t.strip()) for t in texts) > 200 * max(1, min(len(texts), 20)) // 2


# --- finding the company's own annual report --------------------------------------------------


def _brand(host: str) -> str:
    return site_host(host).split(".")[0]


def _same_brand(url: str, website: str | None, brand_words: set[str]) -> bool:
    """Investor sites are often on another domain (corporate.greggs.co.uk for greggs.com)."""
    host = urlparse(url).netloc.lower()
    if website and site_host(url).endswith(site_host(website).split(".", 1)[-1]) and \
            _brand(website) in host:
        return True
    return any(w in host for w in brand_words if len(w) >= 4)


def report_candidates(links: list[tuple[str, str]], year: int) -> list[tuple[int, str]]:
    """Score (url, link text) pairs that look like this year's annual report PDF."""
    yy = f"{year % 100:02d}"
    scored = []
    for url, text in links:
        if not _PDF_LINK.search(url):
            continue
        hay = f"{url} {text}"
        if _NOT_REPORT.search(hay) or not _REPORT_WORDS.search(hay):
            continue
        score = 10
        if str(year) in hay:
            score += 20
        elif re.search(rf"(^|[^0-9]){yy}([^0-9]|$)", url):
            score += 12
        elif re.search(r"(19|20)\d\d", hay):
            score -= 15  # names a different year
        scored.append((score, url))
    scored.sort(key=lambda s: -s[0])
    return scored


def _registered_words(text: str) -> str:
    """For finding a registered name however its suffix is written."""
    flat = " ".join(re.findall(r"[a-z0-9]+", text.lower()))
    return f" {flat} ".replace(" public limited company ", " plc ").replace(" limited ", " ltd ")


def verify_report(texts: list[str], company_name: str, made_up: date, *, owned: bool = False) -> bool:
    """The report must name the company and its exact year-end date. For a company with a
    parent (`owned`) that isn't enough: the group's report names its subsidiaries too, and its
    figures must not pass for this company's. Its full registered name must be up front."""
    head = "\n".join(texts[:40] + texts[-60:]).lower()
    core = core_name(company_name)
    if owned and _registered_words(company_name) not in _registered_words("\n".join(texts[:5])):
        return False
    return bool(core) and core.split()[0] in head and \
        any(form.lower() in head for form in date_forms(made_up))


def find_annual_report(crawler, *, company_name: str, made_up: date, website: str | None,
                       seed_links: list[tuple[str, str]], http: httpx.Client,
                       owned: bool = False) -> tuple[str, list[str]] | None:
    """Look for the text PDF of the annual report for the year ending `made_up`.
    Returns (url, page texts) or None."""
    brand_words = set(core_name(company_name).split()) | ({_brand(website)} if website else set())
    links = list(seed_links)

    # Follow annual-report, investor and corporate pages (also on the brand's other
    # domains, e.g. corporate.greggs.co.uk), up to two levels deep.
    def investor_pages(candidates: list[tuple[str, str]]) -> list[str]:
        return [u for u, t in candidates if u.startswith("http") and not _PDF_LINK.search(u)
                and _INVESTOR_PAGE.search(f"{urlparse(u).netloc} {urlparse(u).path} {t}")
                and _same_brand(u, website, brand_words)]

    visited: set[str] = set()
    frontier = investor_pages(links)
    for _ in range(2):
        found: list[tuple[str, str]] = []
        for url in list(dict.fromkeys(frontier)):
            if len(visited) >= MAX_HOPS or url in visited:
                continue
            visited.add(url)
            page = crawler.fetch(url, "investors", [])
            if page is not None and page.status_code == 200:
                found.extend(page.links)
        links.extend(found)
        if report_candidates(links, made_up.year):
            break
        frontier = investor_pages(found)

    for _, url in report_candidates(links, made_up.year)[:MAX_CANDIDATES]:
        if not crawler.allowed(url):
            continue
        try:
            # stops reading at the cap instead of loading an endless response into memory
            resp, content = get_capped(http, url, MAX_PDF_BYTES)
        except httpx.HTTPError:  # includes TooLarge and BlockedAddress
            continue
        if resp.status_code != 200 or not content.startswith(b"%PDF"):
            continue
        texts = pdf_page_texts(content)
        if has_text_layer(texts) and verify_report(texts, company_name, made_up, owned=owned):
            return url, texts
    return None


# --- OCR of the Companies House scan --------------------------------------------------------


def tesseract_path() -> str | None:
    found = os.environ.get("TESSERACT_CMD") or shutil.which("tesseract")
    if found:
        return found
    default = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
    return default if os.path.exists(default) else None


def _page_images(data: bytes) -> list:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    images = []
    for page in reader.pages:
        try:
            imgs = page.images
            images.append(imgs[0].image if imgs else None)
        except Exception:
            images.append(None)
    return images


def _ocr(image, width: int) -> str:
    import pytesseract

    if image is None:
        return ""
    img = image.convert("L")
    if img.width > width:
        img = img.resize((width, max(1, int(img.height * width / img.width))))
    try:
        return pytesseract.image_to_string(img)
    except Exception:
        return ""


def ocr_document(data: bytes, *, cache=None, cache_key: str = "", workers: int | None = None,
                 progress=None) -> tuple[list[str], list[PdfPage]]:
    """OCR every page quickly, choose the pages worth reading, then OCR those at a
    higher resolution. Returns (quick texts, chosen pages)."""
    import pytesseract

    pytesseract.pytesseract.tesseract_cmd = tesseract_path()
    images = _page_images(data)
    workers = workers or max(2, (os.cpu_count() or 4) - 1)

    quick = (cache.get(cache_key + "#quick") or {}).get("pages") if cache is not None else None
    if quick is None or len(quick) != len(images):
        if progress:
            progress(f"Reading {len(images)} scanned pages (quick pass)")
        with ThreadPoolExecutor(max_workers=workers) as pool:
            quick = list(pool.map(lambda im: _ocr(im, QUICK_OCR_WIDTH), images))
        if cache is not None:
            cache.put(cache_key + "#quick", {"pages": quick})

    chosen = select_pages(quick)
    sharp = (cache.get(cache_key + "#sharp") or {}).get("pages", {}) if cache is not None else {}
    todo = [p for p in chosen if str(p.number) not in sharp]
    if todo:
        if progress:
            progress(f"Reading {len(todo)} chosen pages at full detail")
        with ThreadPoolExecutor(max_workers=workers) as pool:
            texts = list(pool.map(lambda p: _ocr(images[p.number - 1], FULL_OCR_WIDTH), todo))
        sharp.update({str(p.number): t for p, t in zip(todo, texts, strict=True)})
        if cache is not None:
            cache.put(cache_key + "#sharp", {"pages": sharp})
    for p in chosen:
        p.text = sharp.get(str(p.number)) or p.text
    return quick, chosen


def narrative_document(data: bytes, *, cache=None, cache_key: str = "", workers: int | None = None,
                       progress=None) -> tuple[list[PdfPage], list[str], str]:
    """The narrative pages of one filed PDF (or ESEF report XHTML) with their text page by
    page: (pages, notes, "text" or "ocr"). A scan gets a quick pass to choose pages, then each is read at the
    scan's full resolution and column by column, because quotes are checked against this text."""
    xhtml = is_xhtml(data)
    texts = page_texts(data) if xhtml else pdf_page_texts(data)
    if xhtml or has_text_layer(texts):
        pages, notes = narrative_pages(texts)
        return pages, notes, "text"
    if tesseract_path() is None:
        return [], ["the filed accounts are a scanned image and Tesseract (OCR) isn't installed"], "ocr"
    import pytesseract

    pytesseract.pytesseract.tesseract_cmd = tesseract_path()
    images = _page_images(data)
    workers = workers or max(2, min(12, (os.cpu_count() or 4) - 1))
    quick = (cache.get(cache_key + "#quick") or {}).get("pages") if cache is not None else None
    if quick is None or len(quick) != len(images):
        if progress:
            progress(f"Reading {len(images)} scanned pages (quick pass)")
        with ThreadPoolExecutor(max_workers=workers) as pool:
            quick = list(pool.map(lambda im: _ocr(im, QUICK_OCR_WIDTH), images))
        if cache is not None:
            cache.put(cache_key + "#quick", {"pages": quick})
    pages, notes = narrative_pages(quick)
    if progress:
        progress(f"Reading {len(pages)} narrative pages at full detail")
    with ThreadPoolExecutor(max_workers=workers) as pool:
        sharp = list(pool.map(lambda p: read_in_columns(
            images[p.number - 1], lambda im: _ocr(im, NATIVE_OCR_WIDTH)), pages))
    for page, text in zip(pages, sharp, strict=True):
        page.text = text or page.text
    return pages, notes, "ocr"


# --- putting it together ----------------------------------------------------------------------


def get_accounts_document(client: CompaniesHouseClient, number: str, company_name: str, *,
                          crawler=None, website: str | None = None,
                          seed_links: list[tuple[str, str]] | None = None, cache=None,
                          progress=None, search=None, owned: bool = False) -> AccountsDocument | None:
    """The pages of the latest accounts worth reading, or None if the latest accounts
    are already machine-readable (iXBRL) or nothing could be read."""
    item = latest_accounts_filing(client, number)
    if item is None:
        return None
    meta = item["links"]["document_metadata"]
    formats = client.document_formats(meta)
    if IXBRL in formats:
        return None  # accounts.py reads those exactly
    made_up = made_up_date(item)
    notes: list[str] = []

    if ZIP in formats:  # the filed document is the annual report, with real text
        url = filing_document_url(number, item, zipped=True) or meta
        try:
            texts = page_texts(report_xhtml(
                client.document_content(meta, ZIP, max_bytes=MAX_ZIP_BYTES)))
        except (CompaniesHouseError, EsefError) as e:
            notes.append(f"the filed accounts ZIP couldn't be read: {e}")
        else:
            return AccountsDocument("annual_report", url, made_up, item.get("date"), len(texts),
                                    select_pages(texts), notes,
                                    political_statement("\n".join(texts)),
                                    _parent_statements(texts))

    if crawler is not None and made_up is not None:
        if progress:
            progress("Looking for the company's own annual report")
        with safe_client(timeout=60) as http:
            found = find_annual_report(crawler, company_name=company_name, made_up=made_up,
                                       website=website, seed_links=seed_links or [], http=http,
                                       owned=owned)
            if found is None and search is not None:
                # Not linked from anywhere we looked: ask web search for it.
                if progress:
                    progress("Searching the web for the annual report")
                results = search.search(f'"{core_name(company_name)}" annual report {made_up.year}',
                                        max_results=8)
                if results:
                    found = find_annual_report(
                        crawler, company_name=company_name, made_up=made_up, website=website,
                        seed_links=[(r.url, r.title) for r in results], http=http, owned=owned)
        if found is not None:
            url, texts = found
            return AccountsDocument("annual_report", url, made_up, item.get("date"), len(texts),
                                    select_pages(texts), notes,
                                    political_statement(" ".join(texts)),
                                    _parent_statements(texts))
        notes.append("the company's own annual report PDF wasn't found")

    if ZIP in formats and PDF not in formats:  # no scan to fall back on
        return AccountsDocument("annual_report",
                                filing_document_url(number, item, zipped=True) or meta,
                                made_up, item.get("date"), 0, [], notes)
    if tesseract_path() is None:
        notes.append("the filed accounts are a scanned image and Tesseract (OCR) isn't installed")
        return AccountsDocument("ocr", filing_document_url(number, item) or meta, made_up,
                                item.get("date"), 0, [], notes)
    try:
        data = client.document_content(meta, PDF, max_bytes=MAX_PDF_BYTES)
    except CompaniesHouseError as e:
        notes.append(f"the filed accounts PDF couldn't be downloaded: {e}")
        return AccountsDocument("ocr", meta, made_up, item.get("date"), 0, [], notes)
    texts = pdf_page_texts(data)
    if has_text_layer(texts):  # a filed PDF that does have text after all
        return AccountsDocument("annual_report", filing_document_url(number, item) or meta, made_up,
                                item.get("date"), len(texts), select_pages(texts), notes,
                                political_statement(" ".join(texts)),
                                _parent_statements(texts))
    quick, chosen = ocr_document(data, cache=cache, cache_key=meta, progress=progress)
    return AccountsDocument("ocr", filing_document_url(number, item) or meta, made_up,
                            item.get("date"), len(quick), chosen, notes,
                            political_statement(" ".join(quick)),
                            # The pages read in full detail misread fewer names.
                            _parent_statements([p.text for p in chosen]) or _parent_statements(quick))
