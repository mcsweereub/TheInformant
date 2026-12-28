"""UK public-sector contracts awarded to the company, from two free official sources:

* Contracts Finder's search API (awards published since 2015 by central government, the
  NHS, councils and other public bodies). The keyword search matches supplier names among
  other text, so each award is kept only if one of its named suppliers is the company
  (same name without legal suffixes).
* Find a Tender, where most awards made since 24 February 2025 are published, through a
  local index (see find_a_tender.py).

An award on both is listed once. Framework awards name many suppliers; their value is the
whole framework's, so only awards won alone count towards `sole_supplier_value`.
"""

from __future__ import annotations

import html
import json
import re
import sqlite3
from collections import Counter
from datetime import date, datetime

import httpx

from ..schema import PublicContract, PublicContracts, Source
from .fetchutil import api_client, cached_post_json
from .find_a_tender import NOTICE_URL as FTS_NOTICE_URL
from .find_a_tender import SITE_URL as FTS_URL
from .find_a_tender import AwardStore, name_key
from .website.extract import legal_key

SEARCH_URL = "https://www.contractsfinder.service.gov.uk/api/rest/2/search_notices/json"
NOTICE_URL = "https://www.contractsfinder.service.gov.uk/Notice/{id}"
PAGE_SIZE = 1000  # the API's largest page
MAX_ITEMS = 100


def _date(value: str | None) -> date | None:
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).date() if value else None
    except ValueError:
        return None


def suppliers_of(field: str | None) -> list[str]:
    """'Softcat plc,Phoenix Software Ltd' -> both names, unescaped."""
    return [s.strip() for s in html.unescape(field or "").split(",") if s.strip()]


def is_supplier(name: str, wanted: str) -> bool:
    """True if a supplier name as written on a notice is the company: 'SOFTCAT LTD - FCA',
    'Softcat Ltd (Head Office)' and 'SoftCat PLC' all match 'softcat'."""
    return bool(wanted) and name_key(name) == wanted


def search_term(company_name: str) -> str:
    """The registered name without its legal suffix: 'SOFTCAT PLC' -> 'Softcat'."""
    return re.sub(r"\b(limited|ltd|plc|llp|l\.l\.p\.|p\.l\.c\.)\.?$", "", company_name.strip(),
                  flags=re.I).strip().title()


def _contracts_finder(company_name: str, term: str, notes: list[str], cache,
                      http: httpx.Client | None) -> list[PublicContract] | None:
    """Awards to the company on Contracts Finder, or None if it couldn't be searched."""
    wanted = legal_key(company_name)
    if len(wanted) < 3:
        notes.append("name too short to search Contracts Finder reliably")
        return None
    own = http is None
    http = http or api_client(timeout=60)
    # Quoted, or each word is searched for separately ("software" alone matches 20,000+).
    body = {"searchCriteria": {"keyword": f'"{term}"', "statuses": ["Awarded"]}, "size": PAGE_SIZE}
    try:
        data = json.loads(cached_post_json(http, cache, SEARCH_URL, body))
    except (httpx.HTTPError, ValueError) as e:
        notes.append(f"Contracts Finder search failed: {type(e).__name__}")
        return None
    finally:
        if own:
            http.close()

    items: list[PublicContract] = []
    for notice in data.get("noticeList") or []:
        it = notice.get("item") or {}
        names = suppliers_of(it.get("awardedSupplier"))
        if not any(is_supplier(n, wanted) for n in names):
            continue
        url = NOTICE_URL.format(id=it["id"]) if it.get("id") else None
        items.append(PublicContract(
            title=html.unescape(it.get("title") or "").strip() or "(untitled)",
            buyer=html.unescape(it.get("organisationName") or "").strip() or None,
            value=it.get("awardedValue") or None,
            awarded_on=_date(it.get("awardedDate")), start=_date(it.get("start")),
            end=_date(it.get("end")), category=it.get("cpvDescription") or None,
            region=it.get("regionText") or None, suppliers=len(set(n.lower() for n in names)) or 1,
            url=url, sources=[Source(name="contracts_finder", url=url)]))
    hits = data.get("hitCount") or 0
    if hits > PAGE_SIZE:
        notes.append(f"the search matched {hits} notices; only the first {PAGE_SIZE} were checked")
    return items


def _find_a_tender(store: AwardStore, company_number: str | None, company_name: str,
                   notes: list[str]) -> list[PublicContract] | None:
    """Awards to the company in the local Find a Tender index, or None if it can't be read."""
    try:
        rows = store.awards_to(company_number, company_name)
    except sqlite3.Error as e:
        notes.append(f"the local Find a Tender data could not be read: {e}")
        return None
    items = []
    for row in rows:
        url = FTS_NOTICE_URL.format(id=row["notice"]) if row["notice"] else None
        items.append(PublicContract(
            title=row["title"] or "(untitled)", buyer=row["buyer"], value=row["value"],
            value_includes_vat=bool(row["vat"]), awarded_on=_date(row["awarded"]),
            start=_date(row["start"]), end=_date(row["end"]), category=row["category"],
            suppliers=row["suppliers"], url=url, reference=f"{row['ocid']}/{row['award_id']}",
            sources=[Source(name="find_a_tender", url=url)]))
    return items


def _same_award(c: PublicContract) -> tuple | None:
    """What identifies one award across the two sources: buyer, title and award date."""
    def plain(text: str | None) -> str:
        return " ".join(re.findall(r"[a-z0-9]+", (text or "").lower()))

    key = (plain(c.buyer), plain(c.title), c.awarded_on)
    return key if all(key) else None


def merge_sources(finder: list[PublicContract],
                  tender: list[PublicContract]) -> list[PublicContract]:
    """Both lists with each shared award once: the Contracts Finder entry, also citing
    Find a Tender. One entry absorbs at most one other, so two lots with the same title
    listed on both sides stay two."""
    unpaired: dict[tuple, list[PublicContract]] = {}
    for c in finder:
        if key := _same_award(c):
            unpaired.setdefault(key, []).append(c)
    extra = []
    for c in tender:
        matches = unpaired.get(_same_award(c))
        if not matches:
            extra.append(c)
            continue
        kept = matches.pop(0)
        kept.sources += c.sources
        kept.reference = c.reference  # so a later comparison knows it from either source
        kept.suppliers = max(kept.suppliers, c.suppliers)
        if not kept.value:
            kept.value, kept.value_includes_vat = c.value, c.value_includes_vat
    return finder + extra


def fetch_contracts(company_name: str, *, company_number: str | None = None,
                    find_a_tender: AwardStore | None = None, cache=None,
                    http: httpx.Client | None = None) -> PublicContracts:
    """Contracts Finder, plus Find a Tender when its local index is given."""
    term = search_term(company_name)
    section = PublicContracts(searched_for=term)
    finder = _contracts_finder(company_name, term, section.notes, cache, http)
    tender = None
    if find_a_tender is not None and find_a_tender.exists():
        tender = _find_a_tender(find_a_tender, company_number, company_name, section.notes)

    items = merge_sources(finder or [], tender or [])
    items.sort(key=lambda c: c.awarded_on or date.min, reverse=True)
    section.found = len(items)
    sole = [c.value for c in items if c.suppliers == 1 and c.value]
    section.sole_supplier_value = round(sum(sole), 2) if sole else None
    section.top_buyers = dict(Counter(c.buyer for c in items if c.buyer).most_common(10))
    section.items = items[:MAX_ITEMS]
    if finder is not None:
        section.sources.append(Source(name="contracts_finder",
                                      url="https://www.contractsfinder.service.gov.uk"))
    if tender is not None:
        built = find_a_tender.built_at()
        section.sources.append(Source(name="find_a_tender", url=FTS_URL,
                                      **({"retrieved_at": built} if built else {})))
    if len(items) > MAX_ITEMS:
        section.notes.append(f"{len(items)} awards found; the newest {MAX_ITEMS} are listed")
    return section


def contracts_material(section: PublicContracts):
    """The awards as LLM material: who buys from the company and what for."""
    from .website.parse import Page

    if not section.items:
        return None
    lines = []
    for c in section.items[:40]:
        when = c.awarded_on.isoformat() if c.awarded_on else "undated"
        shared = f" (shared with {c.suppliers - 1} other suppliers)" if c.suppliers > 1 else ""
        vat = " including VAT" if c.value_includes_vat else ""
        value = f", £{c.value:,.0f}{vat}" if c.value else ""
        lines.append(f"{when}: {c.buyer or 'a public body'} awarded \"{c.title}\"{value}{shared}")
    return Page(url="https://www.contractsfinder.service.gov.uk", kind="public_contracts",
                status_code=200, title="UK public-sector contracts awarded to the company "
                                       "(Contracts Finder and Find a Tender)", text="\n".join(lines))
