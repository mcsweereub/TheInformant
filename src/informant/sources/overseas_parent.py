"""Which overseas parent to look for, and where.

Candidates, closest to "who consolidates this company" first: the parents its accounts
note names, then the LEI record's parents (accounting consolidation), then registered
controllers (PSC: control, not necessarily consolidation). Each is routed by country:
Norway to Brønnøysund, the EEA to filings.xbrl.org, and every one that those don't answer
to the SEC, which also holds 20-F filers from abroad. The first with accounts wins. When
none has any, the parent is named with its country and a register to search by hand.
"""

from __future__ import annotations

from urllib.parse import quote_plus

import httpx

from ..schema import CompanyProfile, OverseasParentAccounts, ParentRef, Source
from . import brreg, esef_index, sec_edgar
from .gleif import API as GLEIF_API
from .gleif import Gleif
from .land_registry import is_overseas_number
from .parent_match import (
    EEA,
    ParentQuery,
    RouteResult,
    best_matches,
    country_code,
    country_name,
    name_parts,
)

MAX_CANDIDATES = 4
_REGISTERS = {
    "DE": "https://www.unternehmensregister.de/",
    "DK": "https://datacvr.virk.dk/",
    "FR": "https://data.inpi.fr/",
    "IE": "https://core.cro.ie/",
    "JP": "https://disclosure2.edinet-fsa.go.jp/",
    "NL": "https://www.kvk.nl/zoeken/",
    "NO": "https://virksomhet.brreg.no/nb/oppslag/enheter",
}
_EU_REGISTERS = ("https://e-justice.europa.eu/topics/registers-business-insolvency-land/"
                 "business-registers-search-company-eu_en")


def register_url(country: str, name: str, lei: str | None) -> str:
    """Where a person can search for the parent's accounts."""
    if country == "US":
        return f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&company={quote_plus(name)}"
    if country in _REGISTERS:
        return _REGISTERS[country]
    if country in EEA:
        return _EU_REGISTERS
    return f"https://search.gleif.org/#/record/{lei}" if lei else "https://search.gleif.org/"


def parent_candidates(profile: CompanyProfile) -> tuple[list[ParentRef], list[str]]:
    """Parents incorporated outside the UK, and notes on any that couldn't be placed.
    What one source says about a parent (country, LEI, register number) fills in what
    another leaves out, unless they name different countries."""
    fin, lei = profile.financials, profile.lei
    found: list[tuple[str, str | None, str, str | None, str | None, str | None]] = []
    for parent, relation in ((fin.smallest_group_parent, "smallest group in the accounts note"),
                             (fin.largest_group_parent, "largest group in the accounts note")):
        if parent is not None:
            found.append((parent.name, country_code(parent.registered_office), relation,
                          None, None, None))
    stated = profile.ultimate_parent
    if stated.found_in == "accounts":
        found.append((stated.name, stated.country, "ultimate parent in the accounts", None, None, None))
    for parent, relation in ((lei.direct_parent, "direct parent on the LEI record"),
                             (lei.ultimate_parent, "ultimate parent on the LEI record")):
        if parent is not None:
            found.append((parent.name, country_code(parent.country), relation, parent.lei,
                          parent.register_number, parent.registration_authority))
    for parent in reversed(profile.ownership.parents):  # the top of the chain first
        # A UK company number means a UK company; FC and OE numbers are foreign ones.
        if not parent.company_number or is_overseas_number(parent.company_number):
            found.append((parent.name, country_code(parent.country_registered),
                          "registered controller (PSC)", None, None, None))

    refs: list[ParentRef] = []
    unplaced: dict[str, str] = {}
    own = name_parts(profile.identity.name)
    for name, country, relation, lei_code, number, authority in found:
        if name_parts(name) == own and country in (None, "GB"):
            continue
        same = next((r for r in refs if best_matches(name, [(r.name, 0)])
                     and (country is None or r.country == country)), None)
        if same is not None:
            same.lei = same.lei or lei_code
            same.register_number = same.register_number or number
            same.registration_authority = same.registration_authority or authority
        elif country is None:
            unplaced[name] = relation
        elif country != "GB":
            refs.append(ParentRef(name=name, country=country, relation=relation, lei=lei_code,
                                  register_number=number, registration_authority=authority))
    placed = {name_parts(name)[0] for name, country, *_ in found if country}
    notes = [f"{name} ({relation}): no country is given, so it wasn't looked up"
             for name, relation in unplaced.items() if name_parts(name)[0] not in placed]
    return refs[:MAX_CANDIDATES], notes


def find_lei(parent: ParentRef, *, cache=None, http: httpx.Client | None = None
             ) -> tuple[dict | None, list[str]]:
    """The parent's GLEIF record, matched on legal name and country, or the look-alikes."""
    gleif = Gleif(cache=cache, http=http)
    try:
        doc = gleif.get(f"{GLEIF_API}/lei-records", {
            "filter[fulltext]": name_parts(parent.name)[0],
            "filter[entity.legalAddress.country]": parent.country, "page[size]": 50})
        records = {r["id"]: r for r in (doc or {}).get("data") or []
                   if r["attributes"]["entity"].get("status") != "INACTIVE"}
        names = [(r["attributes"]["entity"]["legalName"]["name"], lei) for lei, r in records.items()]
        matches = best_matches(parent.name, names)
        if len(matches) > 1:
            return None, [f"{records[m]['attributes']['entity']['legalName']['name']} (LEI {m})"
                          for m in matches]
        return (records[matches[0]] if matches else None), []
    finally:
        if http is None:
            gleif.http.close()


def _try(parent: ParentRef, cache, down: set[str]) -> RouteResult:
    """Every source that could hold this parent's accounts, until one does. `down` collects
    slow sources that failed, so the next candidate doesn't wait for them again."""
    query = ParentQuery(name=parent.name, country=parent.country, lei=parent.lei,
                        register_number=parent.register_number)
    tried = RouteResult()

    def add(route: RouteResult) -> bool:
        tried.notes.extend(route.notes)
        tried.ambiguous.extend(route.ambiguous)
        tried.failed = tried.failed or route.failed
        if route.found:
            route.notes, route.failed = tried.notes, False
        return route.found

    if parent.country == "NO":
        route = brreg.lookup(query, cache=cache)
        if add(route):
            return route
    if parent.country in EEA:
        if not query.lei:
            try:
                record, look_alikes = find_lei(parent, cache=cache)
                tried.ambiguous.extend(look_alikes)
                if record:
                    parent.lei = query.lei = record["id"]
            except (httpx.HTTPError, ValueError, KeyError) as e:
                tried.notes.append(f"GLEIF search failed: {type(e).__name__}")
                tried.failed = True
        if "esef_index" in down:
            route = RouteResult(notes=["filings.xbrl.org wasn't asked again after it failed"], failed=True)
        else:
            route = esef_index.lookup(query, cache=cache)
            if route.failed:
                down.add("esef_index")
        if add(route):
            return route
    # A Norwegian or EU parent can be a 20-F filer; anyone else only has the SEC.
    route = sec_edgar.lookup(query, cache=cache)
    if add(route):
        return route
    return tried


def fetch_overseas_parent(profile: CompanyProfile, *, cache=None) -> OverseasParentAccounts:
    """The group accounts of the company's overseas parent. An empty section (no status)
    when no overseas parent is known."""
    candidates, notes = parent_candidates(profile)
    section = OverseasParentAccounts(notes=notes)
    if not candidates:
        return section
    first_missed: tuple[ParentRef, RouteResult] | None = None
    missed_notes: list[str] = []
    unchecked = False  # a source that couldn't be asked: then "not found" would overstate it
    down: set[str] = set()
    for parent in candidates:
        result = _try(parent, cache, down)
        if result.found:
            section.status = "found"
            section.parent = parent
            section.matched_name = result.matched_name
            section.years, section.documents = result.years, result.documents
            section.sources = result.sources
            section.notes += missed_notes + [f"{parent.name}: {n}" for n in result.notes]
            section.register_url = register_url(parent.country, parent.name, parent.lei)
            return section
        first_missed = first_missed or (parent, result)
        unchecked = unchecked or result.failed
        section.ambiguous.extend(a for a in result.ambiguous if a not in section.ambiguous)
        missed_notes += [f"{parent.name}: {n}" for n in result.notes]

    parent, _ = first_missed
    section.status = "unchecked" if unchecked else "not_found"
    section.parent = parent
    section.register_url = register_url(parent.country, parent.name, parent.lei)
    section.sources = [Source(name="other", url=section.register_url)]
    section.notes += missed_notes
    if section.ambiguous:
        section.notes.append("more than one company fits the parent's name and country, so none "
                             "was chosen")
    named = ", ".join(f"{c.name} ({country_name(c.country)})" for c in candidates)
    caveat = " (not every source could be checked)" if unchecked else ""
    section.notes.append(f"parent accounts not found{caveat}: {named}. "
                         f"Search by hand: {section.register_url}")
    return section
