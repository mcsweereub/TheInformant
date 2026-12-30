"""Deciding whether two records are the same overseas company, and what its figures are.

A parent is matched on its legal name AND its country. Look-alikes are never guessed
between: when more than one company fits, the caller reports all of them and takes none.
Shared by the parent-accounts sources (sec_edgar, esef_index, brreg).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date

from ..schema import GroupDocument, GroupYear, Source

# --- names ------------------------------------------------------------------------------

# Legal forms that may end a name, each with its one spelling.
_FORMS = {
    "incorporated": "inc", "inc": "inc", "corporation": "corp", "corp": "corp",
    "company": "co", "co": "co", "limited": "ltd", "ltd": "ltd", "plc": "plc", "llc": "llc",
    "lp": "lp", "llp": "llp", "ag": "ag", "aktiengesellschaft": "ag", "se": "se", "kgaa": "kgaa",
    "gmbh": "gmbh", "sa": "sa", "sas": "sas", "sasu": "sas", "sarl": "sarl", "nv": "nv",
    "bv": "bv", "spa": "spa", "srl": "srl", "ab": "ab", "as": "as", "asa": "asa", "aps": "aps",
    "oy": "oy", "oyj": "oyj", "kk": "kk", "pty": "pty",
}


# Letters that don't come apart into a plain letter and an accent.
_LETTERS = str.maketrans({"ø": "o", "æ": "ae", "œ": "oe", "ß": "ss", "ł": "l", "đ": "d"})


def name_parts(name: str) -> tuple[str, str | None]:
    """The name without its legal form, and the form: 'Novo Nordisk A/S' and the SEC's
    'NOVO NORDISK A S' -> ('novo nordisk', 'as')."""
    s = re.sub(r"\s*/[A-Za-z ]{2,4}/?\s*$", "", name)  # the SEC's state tags: "X CORP /DE/"
    s = unicodedata.normalize("NFKD", s.lower().translate(_LETTERS)).encode("ascii", "ignore").decode()
    s = s.replace("&", " and ").replace(".", "")
    s = " ".join(re.sub(r"[^a-z0-9]+", " ", s).split())
    s = re.sub(r"\b([a-z]) ([a-z])$", r"\1\2", s)  # "a/s", "s a" -> "as", "sa"
    words = s.split()
    if words[:1] == ["the"]:
        words = words[1:]
    form = None
    if len(words) > 1 and words[-1] in _FORMS:
        form = _FORMS[words.pop()]
    return " ".join(words), form


def best_matches(wanted: str, candidates: list[tuple[str, object]]) -> list[object]:
    """The candidates whose name is the wanted one. Those with the same legal form win;
    failing that, those where one side simply leaves the form off ('Sodexo' and 'Sodexo
    SA'). Different forms ('X AS' and 'X ASA') are different companies. More than one
    result means the name is ambiguous."""
    stem, form = name_parts(wanted)
    exact, loose = {}, {}
    for name, item in candidates:
        other_stem, other_form = name_parts(name)
        if not stem or other_stem != stem:
            continue
        if other_form == form:
            exact[item] = None
        elif other_form is None or form is None:
            loose[item] = None
    return list(exact or loose)


# --- countries --------------------------------------------------------------------------

_COUNTRIES = {
    "AT": "austria", "AU": "australia", "BE": "belgium", "BG": "bulgaria", "BM": "bermuda",
    "BR": "brazil", "CA": "canada", "CH": "switzerland", "CN": "china|peoples republic of china",
    "CY": "cyprus", "CZ": "czech republic|czechia", "DE": "germany", "DK": "denmark",
    "EE": "estonia", "ES": "spain", "FI": "finland", "FR": "france", "GB": "united kingdom|uk|"
    "england|wales|scotland|northern ireland|great britain", "GG": "guernsey", "GR": "greece",
    "HK": "hong kong", "HR": "croatia", "HU": "hungary", "IE": "ireland", "IL": "israel",
    "IM": "isle of man", "IN": "india", "IS": "iceland", "IT": "italy", "JE": "jersey",
    "JP": "japan", "KR": "south korea|korea|republic of korea", "KY": "cayman islands",
    "LI": "liechtenstein", "LT": "lithuania", "LU": "luxembourg", "LV": "latvia", "MT": "malta",
    "MX": "mexico", "NL": "netherlands|holland", "NO": "norway", "NZ": "new zealand",
    "PL": "poland", "PT": "portugal", "QA": "qatar", "RO": "romania", "SA": "saudi arabia",
    "SE": "sweden", "SG": "singapore", "SI": "slovenia", "SK": "slovakia",
    "AE": "united arab emirates|uae", "VG": "british virgin islands", "ZA": "south africa",
    "US": "united states|united states of america|usa|us|delaware|nevada|new york|new jersey|"
    "california|texas|massachusetts|illinois|pennsylvania|ohio|virginia|washington|florida",
}
US_STATES = frozenset(
    "AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH "
    "NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY".split())
EEA = frozenset("AT BE BG CY CZ DE DK EE ES FI FR GR HR HU IE IS IT LI LT LU LV MT NL NO PL PT "
                "RO SE SI SK".split())
_NAMES = {name: code for code, names in _COUNTRIES.items() for name in names.split("|")}
# Longest first, so "new jersey" isn't Jersey and "northern ireland" isn't Ireland.
_IN_TEXT = re.compile(r"\b(" + "|".join(sorted(_NAMES, key=len, reverse=True)) + r")\b")


def country_code(text: str | None) -> str | None:
    """A two-letter code from a code ('FR'), a country name or an address that names one
    ('6 rue X, Guyancourt, France'; the last one named counts). None when unsure."""
    if not text:
        return None
    text = text.strip()
    if len(text) == 2 and text.isalpha():
        code = "GB" if text.upper() == "UK" else text.upper()
        return code if code in _COUNTRIES else None
    words = " ".join(re.sub(r"[^a-z]+", " ", text.lower().replace(".", "").replace("'", "")).split())
    # "us" is only a country at the very end of an address, never the pronoun.
    found = [m.group(1) for m in _IN_TEXT.finditer(words)
             if m.group(1) != "us" or m.end() == len(words)]
    return _NAMES[found[-1]] if found else None


def country_name(code: str) -> str:
    names = _COUNTRIES.get(code)
    return names.split("|")[0].title() if names else code


# --- what a source found ------------------------------------------------------------------


@dataclass
class ParentQuery:
    name: str
    country: str  # two-letter code
    lei: str | None = None
    register_number: str | None = None


@dataclass
class RouteResult:
    """One source's answer. Empty years and documents mean it has nothing."""

    matched_name: str | None = None
    years: list[GroupYear] = field(default_factory=list)  # newest first
    documents: list[GroupDocument] = field(default_factory=list)
    sources: list[Source] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    ambiguous: list[str] = field(default_factory=list)  # look-alikes; nothing was taken
    failed: bool = False  # couldn't be checked (network, setting missing), not "nothing there"

    @property
    def found(self) -> bool:
        return bool(self.years or self.documents)


# --- tagged figures (XBRL), for SEC and ESEF ------------------------------------------------

# Figure -> the taxonomy concepts that mean it, best first.
CONCEPTS = {
    "US GAAP": {
        "turnover": ("Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax",
                     "RevenueFromContractWithCustomerIncludingAssessedTax", "SalesRevenueNet"),
        "operating_profit": ("OperatingIncomeLoss",),
        "profit_before_tax": (
            "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
            "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments"),
        "profit_after_tax": ("ProfitLoss", "NetIncomeLoss"),
        "total_equity": ("StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
                         "StockholdersEquity"),
        "total_assets": ("Assets",),
        "cash": ("CashAndCashEquivalentsAtCarryingValue",),
    },
    "IFRS": {
        "turnover": ("Revenue", "RevenueFromContractsWithCustomers"),
        "operating_profit": ("ProfitLossFromOperatingActivities",),
        "profit_before_tax": ("ProfitLossBeforeTax",),
        "profit_after_tax": ("ProfitLoss",),
        "total_equity": ("Equity",),
        "total_assets": ("Assets",),
        "cash": ("CashAndCashEquivalents",),
    },
}
AT_YEAR_END = frozenset(("total_equity", "total_assets", "cash"))  # balances, not flows
KEPT_YEARS = 3


@dataclass(frozen=True)
class Fact:
    concept: str
    start: date | None  # None for a balance at a date
    end: date  # the last day covered
    value: float
    currency: str
    filed: str = ""  # later filings restate earlier ones


def group_years(facts: list[Fact], standard: str, parent_name: str,
                source_url: str | None) -> list[GroupYear]:
    """Whole-group annual figures, newest first. Years are those with a full-year flow;
    one currency is used throughout (the one most figures are in, so a convenience
    translation is never mixed with the reporting currency)."""
    if not facts:
        return []
    counts: dict[str, int] = {}
    for f in facts:
        counts[f.currency] = counts.get(f.currency, 0) + 1
    currency = max(counts, key=lambda c: counts[c])
    flows: dict[tuple[str, date], Fact] = {}
    balances: dict[tuple[str, date], Fact] = {}
    for f in sorted((f for f in facts if f.currency == currency), key=lambda f: f.filed):
        if f.start is None:
            balances[f.concept, f.end] = f
        elif 350 <= (f.end - f.start).days <= 380:
            flows[f.concept, f.end] = f
    years = []
    for end in sorted({end for _, end in flows}, reverse=True)[:KEPT_YEARS]:
        figures, used = {}, {}
        for name, concepts in CONCEPTS[standard].items():
            pool = balances if name in AT_YEAR_END else flows
            for concept in concepts:
                if (concept, end) in pool:
                    figures[name], used[name] = pool[concept, end].value, concept
                    break
        years.append(GroupYear(parent_name=parent_name, period_end=end, currency=currency,
                               standard=standard, source_url=source_url, concepts=used,
                               **figures))
    return years
