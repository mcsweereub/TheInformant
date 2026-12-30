"""Group accounts of a parent that files with the US SEC (10-K, or 20-F/40-F from abroad).

Free, no key: https://www.sec.gov/search-filings/edgar-application-programming-interfaces
The SEC asks every automated client for a contact address in its User-Agent, and at most
10 requests a second. The address is the user's to give, so this source is off until
INFORMANT_SEC_CONTACT is set.

The name is turned into a CIK (the SEC's company number) through its two name lists, and a
company is accepted only when its own record puts it in the parent's country. Figures are
the "company facts": whole-group values tagged in annual reports, never segments.
"""

from __future__ import annotations

import json
import os
import threading
import time
from datetime import date

import httpx

from ..schema import GroupDocument, Source
from .fetchutil import USER_AGENT, api_client, cached_get
from .parent_match import (
    CONCEPTS,
    US_STATES,
    Fact,
    ParentQuery,
    RouteResult,
    best_matches,
    country_code,
    group_years,
)

CONTACT_SETTING = "INFORMANT_SEC_CONTACT"
OFF_NOTE = (f"SEC EDGAR was not searched: it asks for a contact address with every request. "
            f"Set {CONTACT_SETTING} (for example an email address) in .env to turn it on.")
TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"  # listed filers
ALL_NAMES_URL = "https://www.sec.gov/Archives/edgar/cik-lookup-data.txt"  # every filer, 13 MB
SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
DOCUMENT_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{folder}/{name}"
FILINGS_URL = "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={cik:010d}&type={form}"
ANNUAL_FORMS = ("10-K", "20-F", "40-F")
MAX_NAMESAKES = 5  # records checked for one name
MIN_GAP = 0.15  # seconds between requests: under 7 a second

_lock = threading.Lock()
_last = 0.0


def _pace(_request) -> None:
    global _last
    with _lock:
        time.sleep(max(0.0, _last + MIN_GAP - time.monotonic()))
        _last = time.monotonic()


def sec_client(contact: str) -> httpx.Client:
    http = api_client(timeout=90, headers={"User-Agent": f"{USER_AGENT} {contact}"})
    hooks = http.event_hooks
    hooks["request"].append(_pace)
    http.event_hooks = hooks
    return http


def _country_of(record: dict) -> str | None:
    """Where the SEC says the company is: its state or country of incorporation, else of
    its business address. US states are codes ('DE' is Delaware, not Germany); other
    places are described by name."""
    business = (record.get("addresses") or {}).get("business") or {}
    for code, description in (
            (record.get("stateOfIncorporation"), record.get("stateOfIncorporationDescription")),
            (business.get("stateOrCountry"), business.get("stateOrCountryDescription"))):
        if code in US_STATES:
            return "US"
        if code:
            return country_code(description or "")
    return None


def _annual_forms(record: dict) -> list[tuple[str, str, str, str]]:
    """(report date, form, accession number, document) of annual reports, newest first."""
    recent = (record.get("filings") or {}).get("recent") or {}
    rows = zip(recent.get("reportDate", []), recent.get("form", []),
               recent.get("accessionNumber", []), recent.get("primaryDocument", []), strict=False)
    return sorted((r for r in rows if r[1] in ANNUAL_FORMS), reverse=True)


def _facts(document: dict, taxonomy: str, standard: str) -> list[Fact]:
    wanted = {c for concepts in CONCEPTS[standard].values() for c in concepts}
    out = []
    for concept, body in ((document.get("facts") or {}).get(taxonomy) or {}).items():
        if concept not in wanted:
            continue
        for unit, entries in (body.get("units") or {}).items():
            if len(unit) != 3:  # shares, per-share amounts
                continue
            for e in entries:
                if not str(e.get("form", "")).startswith(ANNUAL_FORMS):
                    continue
                out.append(Fact(concept=concept,
                                start=date.fromisoformat(e["start"]) if e.get("start") else None,
                                end=date.fromisoformat(e["end"]), value=float(e["val"]),
                                currency=unit, filed=e.get("filed", "")))
    return out


class SecEdgar:
    def __init__(self, contact: str, cache=None, http: httpx.Client | None = None) -> None:
        self.cache = cache
        self.http = http or sec_client(contact)

    def _get(self, url: str) -> str | None:
        try:
            return cached_get(self.http, self.cache, url)
        except httpx.HTTPStatusError as e:
            if e.response.status_code == 404:
                return None
            raise

    def _ciks(self, name: str) -> list[int]:
        tickers = json.loads(self._get(TICKERS_URL) or "{}")
        ciks = best_matches(name, [(row["title"], int(row["cik_str"])) for row in tickers.values()])
        if ciks:
            return ciks
        # Companies with no listed shares (debt only) are in the full list alone.
        rows = []
        for line in (self._get(ALL_NAMES_URL) or "").splitlines():
            title, _, cik = line.rstrip(":").rpartition(":")
            if cik.isdigit():
                rows.append((title, int(cik)))
        return best_matches(name, rows)

    def lookup(self, query: ParentQuery) -> RouteResult:
        result = RouteResult()
        ciks = self._ciks(query.name)
        if len(ciks) > MAX_NAMESAKES:
            result.ambiguous = [f"{len(ciks)} SEC filers named like {query.name!r}"]
            return result
        matches = []
        for cik in ciks:
            body = self._get(SUBMISSIONS_URL.format(cik=cik))
            record = json.loads(body) if body else {}
            annual = _annual_forms(record)
            if annual and _country_of(record) == query.country:
                matches.append((cik, record, annual))
        if len(matches) > 1:
            result.ambiguous = [f"{record.get('name')} (CIK {cik})" for cik, record, _ in matches]
            return result
        if not matches:
            result.notes.append("SEC EDGAR: no annual report filer of that name in that country")
            return result

        cik, record, annual = matches[0]
        name = record.get("name") or query.name
        result.matched_name = name
        page = FILINGS_URL.format(cik=cik, form=annual[0][1])
        result.sources.append(Source(name="sec", url=page))
        for report_date, form, accession, document in annual[:3]:
            if document:
                url = DOCUMENT_URL.format(cik=cik, folder=accession.replace("-", ""), name=document)
                result.documents.append(GroupDocument(
                    title=f"{name}: annual report on Form {form}", url=url,
                    period_end=date.fromisoformat(report_date) if report_date else None))
        body = self._get(FACTS_URL.format(cik=cik))
        facts = json.loads(body) if body else {}
        # A company that changed standards has both; take the one that reaches furthest.
        choices = [group_years(_facts(facts, taxonomy, standard), standard, name,
                               FACTS_URL.format(cik=cik))
                   for taxonomy, standard in (("us-gaap", "US GAAP"), ("ifrs-full", "IFRS"))]
        result.years = max(choices, key=lambda ys: ys[0].period_end if ys else date.min)
        if not result.years:
            result.notes.append("SEC EDGAR has no tagged figures for it; see the annual report")
        return result


def lookup(query: ParentQuery, *, cache=None, http: httpx.Client | None = None) -> RouteResult:
    contact = (os.environ.get(CONTACT_SETTING) or "").strip()
    if not contact:
        return RouteResult(notes=[OFF_NOTE], failed=True)
    own = http is None
    sec = SecEdgar(contact, cache=cache, http=http)
    try:
        return sec.lookup(query)
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as e:
        return RouteResult(notes=[f"SEC EDGAR lookup failed: {type(e).__name__}"], failed=True)
    finally:
        if own:
            sec.http.close()
