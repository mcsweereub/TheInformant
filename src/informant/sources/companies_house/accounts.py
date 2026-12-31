"""Figures from filed accounts.

Most small and medium UK companies file accounts as iXBRL: an XHTML document in
which each figure is tagged with what it means (turnover, net assets...), the
period it belongs to, its unit and scale. Reading those tags gives exact numbers
with no guesswork and no LLM.

Larger companies (groups, PLCs) usually file a PDF only; those figures can't be
read this way. They are listed for the scanned-accounts reader (../scan_backfill.py).

Listed companies may instead file a ZIP (the ESEF format): the XHTML inside it is read like
any iXBRL filing (../esef.py), and the filing is also listed so its text gets read.

A subsidiary may also file its parent's group accounts on its own record (type
PARENT_ACC). Those are listed with a link. None of their figures are read; their explanations of
the group's results are (sources/reasons.py), and kept apart from the company's own.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from bs4 import BeautifulSoup

from ...schema import PERIOD_FIGURES, FinancialPeriod, Financials, ParentAccounts, ScannedFiling
from ..donations import political_statement
from ..esef import MAX_ZIP_BYTES, ZIP, EsefError, page_texts, report_xhtml
from ..group_note import VERSION as NOTE_VERSION
from ..group_note import group_note, readable_text
from ..parent_statement import VERSION as STATEMENT_VERSION
from ..parent_statement import find_statements
from .client import CompaniesHouseClient, CompaniesHouseError
from .mapping import filing_document_url, source

IXBRL = "application/xhtml+xml"
MAX_FILINGS = 10  # each filing carries this year and last, so 10 filings give ~11 years
# Items asked for in the accounts category (one request). An audit-exempt subsidiary files
# about four a year (own accounts, parent's, guarantee, agreement), so this covers 10+ years.
HISTORY_ITEMS = 100
_PERIOD_ENDING = re.compile(r"period ending (\d{1,2})/(\d{1,2})/(\d{4}|\d{2})\b", re.I)

# Which tags feed which field. Taxonomy prefixes vary between accounting packages
# (core:, frs-core:, uk-gaap:, ifrs-full:, ns5:...), so only the name after the
# colon is matched. Earlier names in each tuple win when a filing has several.
FIELD_TAGS: dict[str, tuple[str, ...]] = {
    "turnover": ("TurnoverRevenue", "Revenue", "TurnoverGrossOperatingRevenue", "Turnover"),
    "gross_profit": ("GrossProfitLoss", "GrossProfit"),
    "operating_profit": ("OperatingProfitLoss", "ProfitLossFromOperatingActivities"),
    "profit_before_tax": ("ProfitLossOnOrdinaryActivitiesBeforeTax", "ProfitLossBeforeTax"),
    "profit_loss": ("ProfitLoss", "ProfitLossForPeriod", "ProfitLossOnOrdinaryActivitiesAfterTax"),
    "fixed_assets": ("FixedAssets", "NoncurrentAssets"),
    "current_assets": ("CurrentAssets",),
    "debtors": ("Debtors",),
    "cash": ("CashBankOnHand", "CashBankInHand", "CashCashEquivalents", "CashAndCashEquivalents"),
    "net_current_assets": ("NetCurrentAssetsLiabilities",),
    "total_assets_less_current_liabilities": ("TotalAssetsLessCurrentLiabilities",),
    "net_assets": ("NetAssetsLiabilities", "NetAssetsLiabilitiesIncludingPensionAssetLiability"),
    "equity": ("Equity", "ShareholderFunds"),
    "employees": ("AverageNumberEmployeesDuringPeriod", "EmployeesTotal"),
}
_TAG_TO_FIELD = {
    tag.lower(): (field, rank) for field, tags in FIELD_TAGS.items() for rank, tag in enumerate(tags)
}
# Number formats where the comma is the decimal mark ("1.234,56").
_COMMA_DECIMAL = {"numcommadecimal", "numdotcomma", "numspacecomma"}


def _local(name: str | None) -> str:
    return (name or "").split(":")[-1].lower()


def _find(tag, local: str):
    return tag.find(lambda t: _local(t.name) == local)


def _find_all(tag, local: str):
    return tag.find_all(lambda t: _local(t.name) == local)


def parse_number(text: str, fmt: str | None, scale: str | None, sign: str | None) -> float | None:
    """Turn a tagged figure's display text into a number."""
    kind = _local(fmt)
    text = text.strip()
    if "dash" in kind or kind in ("nocontent", "fixedzero", "zerodash") or text in ("-", "–", "—"):
        value = 0.0
    else:
        if kind in _COMMA_DECIMAL:
            cleaned = text.replace(".", "").replace(" ", "").replace(",", ".")
        else:
            cleaned = text.replace(",", "").replace(" ", "")
        match = re.search(r"\d+(?:\.\d+)?", cleaned)
        if not match:
            return None
        value = float(match.group())
    try:
        power = int(scale or 0)
        if abs(power) > 15:  # nothing real; a huge power would hang the program
            return None
        value *= 10 ** power
    except ValueError:
        pass
    return -value if sign == "-" else value


def parse_ixbrl(document: str | bytes) -> list[dict[str, Any]]:
    """Read headline figures from an iXBRL accounts document.

    Returns up to two periods (this year and the comparative), newest first, as
    dicts ready for FinancialPeriod. Only whole-company totals are used: figures
    broken down by a dimension (per asset class, per director...) are ignored.
    """
    if isinstance(document, bytes):
        document = document.decode("utf-8", errors="replace")
    soup = BeautifulSoup(document, "html.parser")

    # context id -> (period_start, period_end); contexts with dimensions are skipped
    contexts: dict[str, tuple[str | None, str]] = {}
    for ctx in _find_all(soup, "context"):
        segment = _find(ctx, "segment") or _find(ctx, "scenario")
        if segment is not None and segment.find(True) is not None:
            continue
        period = _find(ctx, "period")
        if period is None or not ctx.get("id"):
            continue
        instant, start, end = _find(period, "instant"), _find(period, "startdate"), _find(period, "enddate")
        if instant is not None:
            contexts[ctx["id"]] = (None, instant.get_text(strip=True)[:10])
        elif end is not None:
            contexts[ctx["id"]] = (start.get_text(strip=True)[:10] if start is not None else None,
                                   end.get_text(strip=True)[:10])

    currencies: dict[str, str] = {}
    for unit in _find_all(soup, "unit"):
        measure = _find(unit, "measure")
        if measure is not None and unit.get("id") and "iso4217" in measure.get_text().lower():
            currencies[unit["id"]] = measure.get_text(strip=True).split(":")[-1].upper()

    periods: dict[str, dict[str, Any]] = {}
    ranks: dict[tuple[str, str], int] = {}
    for fact in _find_all(soup, "nonfraction"):
        target = _TAG_TO_FIELD.get(_local(fact.get("name")))
        ctx = contexts.get(fact.get("contextref") or "")
        if target is None or ctx is None:
            continue
        field, rank = target
        start, end = ctx
        value = parse_number(fact.get_text(), fact.get("format"), fact.get("scale"), fact.get("sign"))
        if value is None:
            continue
        period = periods.setdefault(end, {"period_end": end})
        if start and "period_start" not in period:
            period["period_start"] = start
        currency = currencies.get(fact.get("unitref") or "")
        if currency and "currency" not in period:
            period["currency"] = currency
        if ranks.get((end, field), 99) > rank:  # first occurrence of the best-ranked tag wins
            ranks[(end, field)] = rank
            period[field] = int(round(value)) if field == "employees" else value

    def figures(p: dict[str, Any]) -> int:
        return sum(1 for k in p if k in FIELD_TAGS)

    # Opening balances can create a third, nearly empty period: keep real ones only.
    real = [p for p in periods.values() if figures(p) >= 2] or list(periods.values())
    real.sort(key=lambda p: p["period_end"], reverse=True)
    return real[:2]


def document_text(document: str | bytes) -> str:
    """The readable text of an iXBRL document (for the directors' report statements)."""
    if isinstance(document, bytes):
        document = document.decode("utf-8", errors="replace")
    return BeautifulSoup(document, "html.parser").get_text(separator=chr(10))  # one line per block


def is_parent_accounts(item: dict) -> bool:
    return item.get("type") == "PARENT_ACC"


def is_accounts_filing(item: dict) -> bool:
    """Whether the filing is the company's own accounts."""
    # The accounts category also holds AA01 (change of year end) and similar forms.
    # A plc files interim or initial accounts to show it can pay a dividend. They cover part of
    # a year, so their figures aren't a year's, and must not date the next filing's prior year.
    if is_parent_accounts(item) or re.search(r"type-(interim|initial)\b", item.get("description") or ""):
        return False
    return (item.get("description") or "").startswith(("accounts-with", "accounts-amended")) and bool(
        (item.get("links") or {}).get("document_metadata"))


def _iso_date(value: object) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _parent_period_end(values: dict) -> date | None:
    """The year end of parent accounts: the register gives it only in a sentence
    ("... period ending 31/03/25")."""
    if made_up := _iso_date(values.get("made_up_date")):
        return made_up
    match = _PERIOD_ENDING.search(str(values.get("description") or ""))
    if match is None:
        return None
    day, month, year = (int(g) for g in match.groups())
    try:
        return date(year + 2000 if year < 100 else year, month, day)
    except ValueError:
        return None


def parent_accounts(number: str, items: list[dict]) -> list[ParentAccounts]:
    """The parent's group accounts among `items` (newest first, as the register lists
    them): one per year end, the latest filed, newest year first."""
    chosen: dict[object, ParentAccounts] = {}
    for n, item in enumerate(items):
        if not is_parent_accounts(item):
            continue
        values = item.get("description_values") or {}
        end = _parent_period_end(values)
        held = ParentAccounts(
            period_end=end, filed_on=_iso_date(item.get("date")),
            description=values.get("description"), pages=item.get("pages"),
            document_url=filing_document_url(number, item))
        held._meta_url = (item.get("links") or {}).get("document_metadata")
        chosen.setdefault(end or n, held)  # undated ones can't be told apart
    return sorted(chosen.values(), key=lambda p: p.period_end or date.min, reverse=True)


def _made_up(item: dict) -> str:
    return str((item.get("description_values") or {}).get("made_up_date") or item.get("date"))


def _one_per_year(filings: list[dict]) -> list[dict]:
    """The newest filing for each year end (amended accounts replace the originals).
    `filings` is newest first, as the register lists them."""
    chosen: dict[str, dict] = {}
    for item in filings:
        chosen.setdefault(_made_up(item), item)
    return list(chosen.values())


def _read_document(client: CompaniesHouseClient, meta_url: str, latest: bool) -> dict:
    """One filing's figures and statements. "format" says what was read: "xhtml", "zip", or
    "pdf" where there are no tags to read."""
    formats = client.document_formats(meta_url)
    held: dict[str, Any] = {"format": "pdf", "periods": [], "political": None}
    note = None
    statements = None  # None: the text wasn't read (a scan)
    if IXBRL in formats:
        document = client.document_content(meta_url, IXBRL)
        held.update(format="xhtml", periods=parse_ixbrl(document),
                    political=political_statement(document_text(document)))
        if latest:
            note = group_note(document)
            html_text = document.decode("utf-8", errors="replace") if isinstance(document, bytes) else document
            statements = [s.as_dict() for s in find_statements(readable_text(html_text))]
    elif ZIP in formats:
        try:
            document = report_xhtml(client.document_content(meta_url, ZIP, max_bytes=MAX_ZIP_BYTES))
        except (CompaniesHouseError, EsefError) as e:
            if "application/pdf" not in formats:
                raise CompaniesHouseError(str(e)) from e
        else:
            # A whole annual report: its words are split across tags, so it has its own text
            # reader. Its group parents are read with the other pages (accounts_pdf.py).
            text = "\n".join(page_texts(document))
            held.update(format="zip", periods=parse_ixbrl(document), political=political_statement(text))
            if latest:
                statements = [s.as_dict() for s in find_statements(text)]
    if latest:
        held.update(group_note=note, group_note_version=NOTE_VERSION,
                    parent_statements=statements, statement_version=STATEMENT_VERSION)
    return held


def fetch_financials(client: CompaniesHouseClient, number: str, cache=None,
                     max_filings: int = MAX_FILINGS) -> Financials:
    """Read figures from the company's most recent accounts filings."""
    result = Financials(sources=[source(number, "/filing-history?category=accounts")])
    items = client.filing_history(number, limit=HISTORY_ITEMS, category="accounts")
    result.parent_accounts = parent_accounts(number, items)
    filings = _one_per_year([f for f in items if is_accounts_filing(f)])
    if not filings:
        result.notes.append("no accounts have been filed yet")
        return result

    # Only the newest year's notes say who the parents are now.
    latest = max(filings[:max_filings], key=_made_up)
    merged: dict[date, FinancialPeriod] = {}
    pdf_only: list[str] = []
    for item in filings[:max_filings]:
        meta_url = item["links"]["document_metadata"]
        made_up = _made_up(item)
        cached = cache.get(meta_url) if cache is not None else None
        if cached is not None and "political" not in cached:
            cached = None  # cached before statements were read: read the document once more
        if cached is not None and item is latest and (
                "group_note" not in cached or cached.get("group_note_version") != NOTE_VERSION
                or cached.get("statement_version") != STATEMENT_VERSION):
            cached = None  # likewise for the group accounts note, or an older way of finding it
        if cached is not None and not cached.get("periods") and "format" not in cached:
            cached = None  # cached before ZIP filings were read: it may be one
        if cached is None:
            try:
                cached = _read_document(client, meta_url, item is latest)
            except CompaniesHouseError as e:
                result.notes.append(f"accounts made up to {made_up} could not be read: {e}")
                continue
            if cache is not None:
                cache.put(meta_url, {"company_number": number, "made_up": made_up, **cached})
        periods = cached.get("periods") or []
        statement = cached.get("political")
        note = cached.get("group_note")
        esef = cached.get("format") == "zip"
        url = filing_document_url(number, item, zipped=esef)
        if statement and result._political_statement is None:
            result._political_statement = (statement, url)
        if item is latest and note:
            result._group_note = (note, url)
        if item is latest and cached.get("parent_statements") is not None:
            result._parent_statements = (cached["parent_statements"], url)
        if result.latest_filing_format is None:
            result.latest_filing_format = "esef" if esef else "ixbrl" if periods else "pdf"
        if esef or not periods:
            try:
                result._scanned.append(ScannedFiling(
                    date.fromisoformat(made_up[:10]), item.get("date"),
                    url or meta_url, meta_url, esef,
                    "type-group" in (item.get("description") or "")))
            except ValueError:
                pass  # no usable year end: the figures couldn't be dated
        if not periods:
            if esef:
                result.notes.append(f"accounts made up to {made_up} were filed as a ZIP with no "
                                    "tagged figures that could be read")
            else:
                pdf_only.append(made_up)
            continue
        for raw in periods:
            try:
                period = FinancialPeriod(**raw, filed_on=item.get("date"), method="ixbrl",
                                         source_url=url)
            except ValueError:
                continue
            merged.setdefault(period.period_end, period)  # newest filing wins (restatements)

    result.periods = sorted(merged.values(), key=lambda p: p.period_end, reverse=True)
    if pdf_only:
        which = (f"The latest accounts (made up to {pdf_only[0]})" if not result.periods
                 else f"Accounts made up to {', '.join(pdf_only)}")
        result.notes.append(
            f"{which} were filed as a PDF only, so their figures can't be read automatically "
            "(larger companies and groups usually file this way)")
    if result.periods and all(p.turnover is None for p in result.periods):
        result.notes.append(
            "no turnover figure: small companies needn't file a profit and loss account")
    return result


# --- combining figures from several sources --------------------------------------------------

# Two sources can date the same year end a few days apart (52/53-week years).
SAME_YEAR_DAYS = 10


def merge_period(periods: list[FinancialPeriod], new: FinancialPeriod, *,
                 replace_unverified: bool = False) -> bool:
    """Add `new` to `periods` figure by figure. A figure already there stays, unless it is
    unverified and `new` has it verified (or `replace_unverified` says the new source is
    better). Each figure taken keeps its marks, including whether it was read from pages
    (a scan or a PDF). Returns True if anything changed."""
    if new.method in ("ocr", "annual_report"):
        new.from_pages = [n for n in PERIOD_FIGURES if getattr(new, n) is not None]
    old = next((p for p in periods
                if abs((p.period_end - new.period_end).days) <= SAME_YEAR_DAYS), None)
    if old is None:
        periods.append(new)
        periods.sort(key=lambda p: p.period_end, reverse=True)
        return True
    if old.currency != new.currency:
        return False  # never mix currencies within a year
    changed = False
    for name in PERIOD_FIGURES:
        value, doubtful = getattr(new, name), name in new.unverified
        if value is None:
            continue
        better = name in old.unverified and (not doubtful or replace_unverified)
        if getattr(old, name) is None or better:
            setattr(old, name, value)
            changed = True
            if name in old.unverified:
                old.unverified.remove(name)
            if doubtful:
                old.unverified.append(name)
            if name in old.calculated:
                old.calculated.remove(name)
            if name in new.calculated:
                old.calculated.append(name)
            if name in old.from_pages:
                old.from_pages.remove(name)
            if name in new.from_pages:
                old.from_pages.append(name)
    return changed
