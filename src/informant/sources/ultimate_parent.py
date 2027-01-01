"""Who the company's ultimate parent is, and in which country.

The latest accounts say it best, so their sentence comes first (parent_statement.py). Failing
that, the chain of registered corporate controllers (PSC) is followed to its top, and then the
parent on the LEI record (GLEIF) is taken. A register answer is only taken when it really is
the top: a UK company with nothing registered above it may just be a subsidiary whose parent
the register doesn't show. When nothing settles it, the parent is "not identified". Names are
only ever matched whole (legal name, form aside), never by likeness.
"""

from __future__ import annotations

import re

import httpx

from ..schema import CompanyProfile, ParentCompany, Source, UltimateParent
from .companies_house.mapping import source as ch_source
from .gleif import fetch_lei
from .land_registry import is_overseas_number
from .parent_match import country_code, name_parts
from .parent_statement import Statement, choose

_PLC = re.compile(r"\b(plc|p\.l\.c\.|public limited company)\b", re.I)


def _psc_country(p: ParentCompany) -> str | None:
    if p.company_number and not is_overseas_number(p.company_number):
        return "GB"
    return country_code(p.country_registered)


def _same(a: str, b: str) -> bool:
    return name_parts(a)[0] == name_parts(b)[0]


def _register_country(profile: CompanyProfile, name: str) -> str | None:
    """The country the registers give for exactly this name, if they agree on one."""
    lei = profile.lei
    codes = {_psc_country(p) for p in profile.ownership.parents if _same(p.name, name)}
    codes |= {country_code(e.country) for e in (lei.direct_parent, lei.ultimate_parent)
              if e and _same(e.name, name)}
    codes.discard(None)
    return codes.pop() if len(codes) == 1 else None


def _from_accounts(profile: CompanyProfile) -> tuple[UltimateParent | None, list[str]]:
    held = profile.financials._parent_statements
    if held is None:
        return None, ["the latest accounts weren't read for a parent"]
    found, url = held
    own = name_parts(profile.identity.name)[0]
    statement, clash = choose([s for s in (Statement(**d) for d in found)
                               if name_parts(s.name)[0] != own])
    if statement is None:
        if clash:
            return None, ["the latest accounts name more than one ultimate parent ("
                          + "; ".join(clash) + "), so none was taken from them"]
        return None, ["no sentence naming an ultimate parent was read in the latest accounts"]
    return UltimateParent(
        status="identified", name=statement.name, found_in="accounts",
        country=statement.country or _register_country(profile, statement.name),
        evidence=statement.sentence,
        sources=[Source(name="companies_house", url=url)]), []


def _chain_top(profile: CompanyProfile) -> tuple[ParentCompany | None, list[str]]:
    """The one company at the top of the PSC chain, or None and why there isn't one."""
    own = profile.ownership
    if any(n.startswith(("could not look up", "stopped tracing")) for n in own.notes):
        return None, ["the PSC chain couldn't be followed to its end"]
    tops = {name_parts(p.name)[0]: p for p in own.parents if p.is_ultimate}
    if not tops:
        return None, ["the PSC register names no parent company"]
    if len(tops) > 1:
        return None, ["the PSC chain ends at more than one company ("
                      + "; ".join(p.name for p in tops.values()) + ")"]
    return next(iter(tops.values())), []


def _from_psc(profile: CompanyProfile) -> tuple[UltimateParent | None, ParentCompany | None, list[str]]:
    """(the answer, a UK top company that couldn't be confirmed, notes)."""
    top, notes = _chain_top(profile)
    if top is None:
        return None, None, notes
    country = _psc_country(top)
    number = profile.identity.company_number or ""
    said = [f"top of the PSC register chain ({top.level} level(s) up)"]
    if country == "GB":
        owned_by_people = any(c.of_company_number == top.company_number and top.company_number
                              for c in profile.ownership.controllers)
        listed = bool(top.company_number and _PLC.search(top.name))
        if not (owned_by_people or listed):
            return None, top, [f"the PSC chain reaches {top.name}, a UK company with nothing registered "
                               "above it, which doesn't show that it is the top"]
        said.append("controlled by people" if owned_by_people else "a public company with no "
                    "registered corporate owner")
        number = top.company_number
    else:
        said.append("the register can't show whether it has a parent of its own")
    return UltimateParent(
        status="identified", name=top.name, country=country, found_in="psc",
        evidence="; ".join(said), sources=[ch_source(number, "/persons-with-significant-control")]), None, []


def _from_gleif(profile: CompanyProfile, uk_top: ParentCompany | None, *, cache=None,
                http: httpx.Client | None = None, ask: bool = True) -> tuple[UltimateParent | None, list[str]]:
    lei, asked, notes = profile.lei, profile.identity.name, []
    if lei.ultimate_parent is None and uk_top is not None and uk_top.company_number and ask:
        lei = fetch_lei(uk_top.company_number, uk_top.name, cache=cache, http=http).section
        asked = uk_top.name
        notes += [f"{asked}: {n}" for n in lei.notes if n.startswith("GLEIF lookup failed")]
    entity = lei.ultimate_parent
    if entity is None or _same(entity.name, profile.identity.name):
        return None, notes + ["GLEIF records no ultimate parent"]
    return UltimateParent(
        status="identified", name=entity.name, country=country_code(entity.country), found_in="gleif",
        evidence=f"ultimate parent on the LEI record of {asked}",
        sources=[Source(name="gleif", url=f"https://search.gleif.org/#/record/{entity.lei}")]), notes


def find_ultimate_parent(profile: CompanyProfile, *, cache=None, http: httpx.Client | None = None,
                         ask_gleif: bool = True) -> UltimateParent:
    """`ask_gleif` False: don't call GLEIF (the company's own LEI record, if read, is still used)."""
    answer, notes = _from_accounts(profile)
    if answer is None:
        answer, uk_top, more = _from_psc(profile)
        notes += more
        if answer is None:
            answer, more = _from_gleif(profile, uk_top, cache=cache, http=http, ask=ask_gleif)
            notes += more
    if answer is None:
        return UltimateParent(status="not_identified", notes=notes)
    other = profile.lei.ultimate_parent
    if answer.found_in != "gleif" and other and not _same(other.name, answer.name):
        notes.append(f"the LEI record names a different ultimate parent: {other.name}"
                     + (f" ({other.country})" if other.country else ""))
    answer.notes = notes
    return answer
