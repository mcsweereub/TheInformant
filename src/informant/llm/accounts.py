"""Reading figures and facts from the pages of a company's accounts.

The model copies figures exactly as printed, with the unit shown in the column
header (e.g. "£m"); code converts them and checks every figure appears in the
page text, so a misread or invented number is dropped rather than stored.
Two calls: one for the financial statements, one for the narrative facts.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, Field

from ..schema import GroupParent
from ..sectors import Sector
from .backends.base import CompleteFn
from .evidence import (
    FINDINGS_GUIDE,
    ExtractedFinding,
    ExtractedMeasure,
    FindingList,
    MeasureList,
    check_evidence,
)
from .result import echoed


def _known_unit(value):
    """'£m', "£'000", 'Millions' and so on, as one of the four words."""
    if not isinstance(value, str):
        return value
    v = re.sub(r"[^a-z0-9]", "", value.lower())
    if "000000000" in v or v.startswith("b") or v.endswith("bn"):
        return "billions"
    if "000000" in v or v in ("m", "mn", "gbpm", "usdm", "eurm") or "million" in v:
        return "millions"
    if "000" in v or v in ("k", "gbpk") or "thousand" in v:
        return "thousands"
    return "units"


Unit = Annotated[Literal["units", "thousands", "millions", "billions"], BeforeValidator(_known_unit)]
SCALE = {"units": 1, "thousands": 1_000, "millions": 1_000_000, "billions": 1_000_000_000}
MAX_CHARS = 14_000  # per call, for a local model
CLAUDE_MAX_CHARS = 90_000

_PROMPT_START = """You read pages from a company's annual report and copy out its headline figures for a personal research database. You reply with JSON only.

For the current year and the previous year (the two columns most statements show), give:
period_end: the year-end date as written, e.g. "27 December 2025".
currency: the three-letter code, for example GBP, USD or EUR.
unit: the unit in the column heading: units, thousands (£000 or £'000) or millions (£m).
"""
_PROMPT_END = """
Copy each figure exactly as printed in its column, keeping brackets for negative numbers, for example "1,509.9" or "(12.3)". If the group (consolidated) and the parent company are both shown, use the group figures. Always take the statutory figures, never "adjusted", "underlying" or "excluding" ones. Leave a figure empty if the pages don't show it. Never calculate a figure yourself."""

FIGURES_PROMPT = _PROMPT_START + "turnover (revenue), gross_profit, operating_profit, profit_before_tax, profit_after_tax, total_assets, net_assets (total equity), cash (cash and cash equivalents)." + _PROMPT_END

BANK_FIGURES_PROMPT = _PROMPT_START + """This company is a bank.
total_income: the line "total income" or "total operating income", which is after interest paid. Never use "revenue", "interest income" or "interest receivable": those are before interest paid. Use "net operating income" only if it comes before the impairment charge.
Also give profit_before_tax, profit_after_tax, total_assets, net_assets (total equity, not total liabilities) and customer_deposits ("customer accounts", "customer deposits", "deposits from customers", "deposits by customers" or "deposits at amortised cost from customers"; never deposits by or from banks).""" + _PROMPT_END

INSURER_FIGURES_PROMPT = _PROMPT_START + """This company is an insurer.
insurance_revenue: the line "insurance revenue", if the pages show it.
gross_written_premiums: "gross premiums written" or "gross written premiums", if the pages show it. It is a different measure from insurance revenue: never put one in the other's place, and don't use net or earned premiums for either.
Also give profit_before_tax, profit_after_tax, total_assets and net_assets (total equity, not total liabilities).
Life insurers may print two profits before tax. For profit_before_tax take the shareholders' line, for example "profit before tax attributable to shareholders' returns". Never take the line that includes policyholders' tax, for example "profit before tax (being tax attributable to shareholders' and policyholders' returns)": if it is the only one shown, leave profit_before_tax empty. A plain "profit before tax" line that mentions neither is fine.""" + _PROMPT_END

_PARENTS_GUIDE = """smallest_group_parent and largest_group_parent: the parent of the smallest, and of the largest, group for which group accounts are drawn up that include this company. Notes often say "the smallest and largest group in which the results are consolidated is that headed by ...": then give the same parent for both. A note may instead just say that this company is included or consolidated in the group accounts of a named parent, or that its named parent prepares them, without saying smallest or largest: give that parent as the smallest, and leave the largest empty unless the note names another. For each give name, registered_office (its registered office address, or else the country it is incorporated in) and copies_from (the address where copies of its group accounts can be obtained). Leave one empty if the pages don't say it: never fill it from the ultimate parent or from an owner."""

PARENTS_PROMPT = """You read extracts from the notes to a company's accounts and record who draws up the group accounts that include it, for a personal research database. You reply with JSON only.

Give, using only what the extracts say:
""" + _PARENTS_GUIDE

FACTS_PROMPT = """You read pages from a company's annual report and record facts about the company for a personal research database. You reply with JSON only.

Give, using only what the pages say (leave a value empty if they don't say it):
principal_activities: one sentence on what the company does, as the report states it.
auditor: the name of the audit firm.
ultimate_controlling_party: the organisation the report names as the ultimate parent or controlling party.
""" + _PARENTS_GUIDE + """
employees: the average number of employees in the latest year, as printed.
substantial_shareholders: organisations the report lists as holding notable stakes (for example in a table of substantial shareholdings), each with its stake as printed. Leave out individual people.
""" + FINDINGS_GUIDE


class _Year(BaseModel):
    period_end: str
    currency: str
    unit: Unit


class ExtractedYear(_Year):
    turnover: str
    gross_profit: str
    operating_profit: str
    profit_before_tax: str
    profit_after_tax: str
    total_assets: str
    net_assets: str
    cash: str


class BankYear(_Year):
    total_income: str
    profit_before_tax: str
    profit_after_tax: str
    total_assets: str
    net_assets: str
    customer_deposits: str


class InsurerYear(_Year):
    insurance_revenue: str
    gross_written_premiums: str
    profit_before_tax: str
    profit_after_tax: str
    total_assets: str
    net_assets: str


class FiguresExtraction(BaseModel):
    years: Annotated[list[ExtractedYear], Field(max_length=2)]


class BankFigures(BaseModel):
    years: Annotated[list[BankYear], Field(max_length=2)]


class InsurerFigures(BaseModel):
    years: Annotated[list[InsurerYear], Field(max_length=2)]


# Each kind of company is only asked for the figures that apply to it.
_FIGURES = {None: (FIGURES_PROMPT, FiguresExtraction), "bank": (BANK_FIGURES_PROMPT, BankFigures),
            "insurer": (INSURER_FIGURES_PROMPT, InsurerFigures)}


class StakeHolder(BaseModel):
    name: str
    stake: str


class ExtractedParent(BaseModel):
    name: str
    registered_office: str
    copies_from: str


class ParentsExtraction(BaseModel):
    smallest_group_parent: ExtractedParent
    largest_group_parent: ExtractedParent


class FactsExtraction(BaseModel):
    principal_activities: str
    auditor: str
    ultimate_controlling_party: str
    smallest_group_parent: ExtractedParent
    largest_group_parent: ExtractedParent
    employees: str
    substantial_shareholders: Annotated[list[StakeHolder], Field(max_length=20)]
    findings: FindingList = []
    measures: MeasureList = []


@dataclass
class AccountsResult:
    periods: list[dict] = field(default_factory=list)  # ready for FinancialPeriod
    principal_activities: str | None = None
    auditor: str | None = None
    ultimate_controlling_party: str | None = None
    smallest_group_parent: GroupParent | None = None
    largest_group_parent: GroupParent | None = None
    shareholders: list[tuple[str, str | None]] = field(default_factory=list)
    findings: list[ExtractedFinding] = field(default_factory=list)
    measures: list[ExtractedMeasure] = field(default_factory=list)
    model: str | None = None
    notes: list[str] = field(default_factory=list)


# --- numbers -------------------------------------------------------------------------------

_DIGITS = re.compile(r"[^\d.]")
_MONTH_NAMES = {m.lower(): i for i, m in enumerate(
    ["January", "February", "March", "April", "May", "June", "July", "August", "September",
     "October", "November", "December"], 1)}


# One printed figure: 1,509.9 / 1 509.9 / 1509.9, or the continental 1.509.900,50.
_PRINTED = re.compile(r"\d{1,3}(?:[,\s\u00a0]\d{3})+(?:\.\d+)?(?!\d)|\d{1,3}(?:\.\d{3}){2,}(?:,\d+)?(?!\d)"
                      r"|\d{1,3}\.\d{3},\d+|\d+(?:\.\d+)?|\.\d+")
_OWN_SCALE = re.compile(r"^[\s)]*(bn|billion|m|mn|million|k|thousand)\b", re.I)
_NIL = re.compile(r"^\W*(nil|zero)\W*$", re.I)
_CURRENCY = {"£": "GBP", "$": "USD", "€": "EUR", "STG": "GBP", "POU": "GBP", "STE": "GBP"}


def _printed(text: str) -> tuple[str, str] | None:
    """(the figure as printed, what follows it), ignoring any note reference after it."""
    m = _PRINTED.search(text or "")
    return (m.group(0), text[m.end():]) if m else None


def parse_figure(text: str) -> float | None:
    """'1,509.9' -> 1509.9; '(12.3)', '-12.3' or '12.3-' -> -12.3; 'nil' -> 0; '' or '-' -> None."""
    t = (text or "").strip()
    if _NIL.match(t):
        return 0.0
    found = _printed(t)
    if found is None:
        return None
    raw, rest = found
    if re.fullmatch(r"\d{1,3}(\.\d{3})+,\d+|\d{1,3}(\.\d{3}){2,}", raw):  # continental
        value = float(raw.replace(".", "").replace(",", "."))
    else:
        value = float(re.sub(r"[,\s\u00a0]", "", raw))
    before = t[:t.index(raw)]
    negative = (("(" in before and ")" in rest) or bool(re.search(r"[-−–]\s*[£$€]?\s*$", before))
                or bool(re.match(r"[-−–](?!\s*\d)", rest)))
    return -value if negative else value


def own_scale(text: str) -> int | None:
    """The scale a figure carries itself: '£1.5m' -> 1,000,000 (whatever the column says)."""
    found = _printed(text or "")
    m = _OWN_SCALE.match(found[1]) if found else None
    if m is None:
        return None
    return {"b": 1_000_000_000, "m": 1_000_000}.get(m.group(1)[0].lower(), 1_000)


def figure_in_text(text: str, page_text_compact: str) -> bool:
    """The figure's digits appear in the pages (ignoring commas and spaces)."""
    if _NIL.match(text or ""):
        return "nil" in page_text_compact.lower()
    found = _printed(text or "")
    digits = _DIGITS.sub("", found[0]) if found else ""
    return len(digits.replace(".", "")) >= 2 and digits in page_text_compact


def currency_code(text: str) -> str:
    t = (text or "").strip().upper()
    if t[:1] in _CURRENCY:
        return _CURRENCY[t[:1]]
    code = re.sub(r"[^A-Z]", "", t)[:3]
    return _CURRENCY.get(code, code) if len(code) == 3 else "GBP"


def _month(word: str) -> int | None:
    w = word.lower()[:3]
    return next((v for k, v in _MONTH_NAMES.items() if k[:3] == w), None) if len(word) >= 3 else None


def parse_date(text: str, fallback: date | None) -> date | None:
    """The year end however it's written: 27 December 2025, 31st Mar 2026, December 31, 2025,
    2025-06-30, 31/12/2025 or 31.12.25 (day first, as UK accounts are)."""
    t = (text or "").strip()
    tries: list[tuple[int, int | None, int]] = []
    if m := re.search(r"(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?([A-Za-z]+)\.?,?\s+(\d{4})", t):
        tries.append((int(m[3]), _month(m[2]), int(m[1])))
    if m := re.search(r"([A-Za-z]+)\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})", t):
        tries.append((int(m[3]), _month(m[1]), int(m[2])))
    if m := re.search(r"(\d{4})-(\d{2})-(\d{2})", t):
        tries.append((int(m[1]), int(m[2]), int(m[3])))
    if m := re.search(r"\b(\d{1,2})[/.](\d{1,2})[/.](\d{4}|\d{2})\b", t):
        year = int(m[3]) + (2000 if len(m[3]) == 2 else 0)
        tries.append((year, int(m[2]), int(m[1])))
    for year, month, day in tries:
        try:
            if month:
                return date(year, month, day)
        except ValueError:
            continue
    return fallback


_OCR_SUFFIXES = {"Ple": "plc", "PIc": "plc", "Pic": "plc", "LLF": "LLP", "Lid": "Ltd", "Ltd.": "Ltd"}


def fix_ocr_name(name: str) -> str:
    """Common OCR slips in company suffixes ("J.P. Morgan Securities Ple" -> "plc")."""
    words = name.split()
    if words and words[-1] in _OCR_SUFFIXES:
        words[-1] = _OCR_SUFFIXES[words[-1]]
    return " ".join(words)


def _pages_text(pages, topics: tuple[str, ...] | None, limit: int = MAX_CHARS) -> str:
    chosen = [p for p in pages if topics is None or set(p.topics) & set(topics)] or list(pages)
    parts, total = [], 0
    for p in chosen:
        block = f"=== PAGE {p.number} ({', '.join(p.topics)})\n{p.text.strip()}"
        if total + len(block) > limit:
            block = block[:max(0, limit - total)]
        parts.append(block)
        total += len(block)
        if total >= limit:
            break
    return "\n\n".join(parts)


# --- grounding -------------------------------------------------------------------------------


def _grounded(value: str, tokens: set[str], share: float) -> str | None:
    """Whole words must appear in the text: all of a name's words, most of a sentence's
    ("holdings" doesn't count just because "shareholdings" does)."""
    v = " ".join((value or "").split())
    if not v or echoed(v) or v.lower() in ("unknown", "none", "n/a", "not stated"):
        return None
    words = re.findall(r"[a-z]{3,}", v.lower())
    return v if words and sum(w in tokens for w in words) / len(words) >= share else None


def _stated_place(value: str, words_and_numbers: set[str]) -> str | None:
    """An address or country: every part, house numbers and postcode included, must be
    in the text."""
    v = " ".join((value or "").split())
    if not v or echoed(v) or v.lower() in ("unknown", "none", "n/a", "not stated"):
        return None
    # "the company's website" is no address once it is out of its sentence.
    if re.search(r"\bweb ?site\b", v, re.I) and not re.search(r"\w\.[a-z]{2}", v, re.I):
        return None
    parts = re.findall(r"[a-z0-9]+", v.lower())
    return v if parts and all(part in words_and_numbers for part in parts) else None


def _group_parent(x: ExtractedParent, text: str) -> GroupParent | None:
    """The parent the model gave, if `text` (what it read) really names it."""
    lower = text.lower()
    name = _grounded(x.name, set(re.findall(r"[a-z]{3,}", lower)), 1.0)
    if name is None:
        # "BP p.l.c." has no word long enough to check, so the whole name must be there.
        whole = " ".join(x.name.split())
        if (re.search(r"[A-Z0-9]{2}", whole) and not re.search(r"[A-Za-z]{3}", whole)
                and re.search(rf"(?<!\w){re.escape(whole.lower())}(?!\w)", " ".join(lower.split()))):
            name = whole
    if name is None:
        return None
    words_and_numbers = set(re.findall(r"[a-z0-9]+", lower))
    return GroupParent(name=fix_ocr_name(name),
                       registered_office=_stated_place(x.registered_office, words_and_numbers),
                       copies_from=_stated_place(x.copies_from, words_and_numbers))


# --- extraction ------------------------------------------------------------------------------


def extract_group_parents(company_name: str, note: str, complete: CompleteFn) -> AccountsResult:
    """The two group parents from `note`, the passages of the accounts notes about group
    accounts. Only those fields (and `notes`) of the result are filled."""
    result = AccountsResult()
    c = complete(PARENTS_PROMPT,
                 f"Company: {company_name}\n\nExtracts:\n\n{note}\n\n=== END OF EXTRACTS\n\n"
                 "Now record the group parents as JSON.", ParentsExtraction)
    result.model = c.model
    if c.data is None:
        result.notes.append(f"group parents not read: {c.notes[-1] if c.notes else 'no result'}")
    else:
        result.smallest_group_parent = _group_parent(c.data.smallest_group_parent, note)
        result.largest_group_parent = _group_parent(c.data.largest_group_parent, note)
    return result


_SOFA = re.compile(r"statement\s+of\s+financial\s+activities", re.I)
_NOT_A_CHARITYS = ("turnover", "gross_profit", "operating_profit", "profit_before_tax", "profit_loss")


def extract_accounts(company_name: str, pages, made_up: date | None,
                     complete: CompleteFn, *, max_chars: int = MAX_CHARS,
                     sector: Sector | None = None) -> AccountsResult:
    result = AccountsResult()
    if not pages:
        return result
    figure_text = _pages_text(pages, ("income_statement", "balance_sheet", "cash_flow", "highlights"),
                              max_chars)
    # The group accounts note is at the back: put it first so the size limit can't cut it off.
    fact_pages = sorted(pages, key=lambda p: "group_parent" not in p.topics)
    fact_text = _pages_text(fact_pages, ("group_parent", "employees", "activities", "shareholders",
                                         "parent", "auditor", "strategy", "risks", "outlook"),
                            max_chars)
    # Page text without commas and spaces, so "1,509.9" and "1509.9" both match.
    compact_all = re.sub(r"[,\s]", "", "\n".join(p.text for p in pages))

    prompt, schema = _FIGURES[sector]
    # A charity's income is not turnover. The model is asked for turnover, so don't keep it.
    charity = any(_SOFA.search(p.text) for p in pages)
    c = complete(prompt,
                 f"Company: {company_name}\n\nPages:\n\n{figure_text}\n\n=== END OF PAGES\n\n"
                 "Now copy out the headline figures as JSON.", schema)
    result.model = c.model
    if c.data is None:
        result.notes.append(f"figures not read: {c.notes[-1] if c.notes else 'no result'}")
    else:
        dropped = 0
        seen_ends: set[date] = set()
        for i, year in enumerate(c.data.years):
            fallback = made_up if i == 0 else (date(made_up.year - 1, made_up.month, min(made_up.day, 28))
                                               if made_up else None)
            end = parse_date(year.period_end, fallback)
            if end is None or end in seen_ends:
                continue
            seen_ends.add(end)
            scale = SCALE.get(year.unit, 1)
            period: dict = {"period_end": end.isoformat(),
                            "currency": currency_code(year.currency)}
            for name in type(year).model_fields.keys() - _Year.model_fields.keys():
                raw = getattr(year, name)
                value = parse_figure(raw)
                if value is None:
                    continue
                if not figure_in_text(raw, compact_all):
                    dropped += 1
                    continue
                key = "profit_loss" if name == "profit_after_tax" else name
                if charity and key in _NOT_A_CHARITYS:
                    continue
                period[key] = value * (own_scale(raw) or scale)
            if len(period) > 2:
                result.periods.append(period)
        if dropped:
            result.notes.append(f"dropped {dropped} figure(s) that don't appear on the pages")

    if fact_text.strip():
        f = complete(FACTS_PROMPT,
                     f"Company: {company_name}\n\nPages:\n\n{fact_text}\n\n=== END OF PAGES\n\n"
                     "Now record the facts as JSON.", FactsExtraction)
        if f.data is None:
            result.notes.append(f"facts not read: {f.notes[-1] if f.notes else 'no result'}")
        else:
            d = f.data
            result.findings, result.measures = check_evidence(d.findings, d.measures, fact_text,
                                                              result.notes)
            tokens = set(re.findall(r"[a-z]{3,}", " ".join(p.text for p in pages).lower()))

            all_text = " ".join(p.text for p in pages)
            # As with activities: no page about group accounts was read, so don't trust a name.
            has_group_note = any("group_parent" in p.topics for p in pages)
            # Only trust a stated activity when a "principal activities" page was read;
            # otherwise the model improvises from whatever page it was given.
            has_activities_page = any("activities" in p.topics for p in pages)
            result.principal_activities = (_grounded(d.principal_activities, tokens, 0.6)
                                           if has_activities_page else None)
            result.auditor = _grounded(d.auditor, tokens, 1.0)
            result.ultimate_controlling_party = _grounded(d.ultimate_controlling_party, tokens, 1.0)
            if has_group_note:
                result.smallest_group_parent = _group_parent(d.smallest_group_parent, all_text)
                result.largest_group_parent = _group_parent(d.largest_group_parent, all_text)
            employees = parse_figure(d.employees)
            if employees and figure_in_text(d.employees, compact_all) and result.periods:
                result.periods[0]["employees"] = int(employees)
            for s in d.substantial_shareholders:
                name = _grounded(s.name, tokens, 1.0)
                if name:
                    # A stake must be a figure ("5.15%"), not a word like "notable".
                    stake = s.stake.strip() if re.search(r"\d", s.stake or "") else None
                    result.shareholders.append((fix_ocr_name(name), stake))
    return result
