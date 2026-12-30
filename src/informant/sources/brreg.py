"""Group accounts of a Norwegian parent, from the Brønnøysund registers (free, no key).

The accounts register returns figures for group accounts (regnskapstype=KONSERN) for the
last few years, and a PDF of each year's filed accounts. The name is turned into an
organisation number through the entity register, unless the LEI record already has it.
"""

from __future__ import annotations

import json
from datetime import date

import httpx

from ..schema import GroupDocument, GroupYear, Source
from .fetchutil import api_client, cached_get
from .parent_match import KEPT_YEARS, ParentQuery, RouteResult, best_matches

ENTITIES_URL = "https://data.brreg.no/enhetsregisteret/api/enheter"
ACCOUNTS_URL = "https://data.brreg.no/regnskapsregisteret/regnskap/{number}"
YEARS_URL = "https://data.brreg.no/regnskapsregisteret/regnskap/aarsregnskap/kopi/{number}/aar"
PDF_URL = "https://data.brreg.no/regnskapsregisteret/regnskap/aarsregnskap/kopi/{number}/{year}"
ENTITY_PAGE = "https://virksomhet.brreg.no/nb/oppslag/enheter/{number}"

# Our figure -> where it sits in the register's record.
_FIGURES = {
    "turnover": ("resultatregnskapResultat", "driftsresultat", "driftsinntekter", "sumDriftsinntekter"),
    "operating_profit": ("resultatregnskapResultat", "driftsresultat", "driftsresultat"),
    "profit_before_tax": ("resultatregnskapResultat", "ordinaertResultatFoerSkattekostnad"),
    "profit_after_tax": ("resultatregnskapResultat", "aarsresultat"),
    "total_equity": ("egenkapitalGjeld", "egenkapital", "sumEgenkapital"),
    "total_assets": ("eiendeler", "sumEiendeler"),
    "cash": ("eiendeler", "sumBankinnskuddOgKontanter"),
}


def _dig(record: dict, path: tuple[str, ...]):
    for key in path:
        record = (record or {}).get(key)
    return record


def _year(record: dict, parent_name: str, url: str) -> GroupYear:
    figures, used = {}, {}
    for name, path in _FIGURES.items():
        value = _dig(record, path)
        if value is not None:
            figures[name], used[name] = float(value), path[-1]
    rules = (record.get("regnkapsprinsipper") or {}).get("regnskapsregler")  # sic
    return GroupYear(parent_name=parent_name,
                     period_end=date.fromisoformat(record["regnskapsperiode"]["tilDato"]),
                     currency=record["valuta"],
                     standard="IFRS" if rules == "IFRS" else "Norwegian GAAP",
                     source_url=url, concepts=used, **figures)


class Brreg:
    def __init__(self, cache=None, http: httpx.Client | None = None) -> None:
        self.cache = cache
        self.http = http or api_client()

    def _get(self, url: str, params: dict | None = None):
        try:
            return json.loads(cached_get(self.http, self.cache, url, params))
        except httpx.HTTPStatusError as e:
            if e.response.status_code in (404, 410):  # 410: the entity was deleted
                return None
            raise

    def _entity(self, query: ParentQuery) -> tuple[dict | None, list[str]]:
        """The entity record, or the look-alikes that stopped one being chosen."""
        number = (query.register_number or "").replace(" ", "")
        if len(number) == 9 and number.isdigit():
            entity = self._get(f"{ENTITIES_URL}/{number}")
            if entity and best_matches(query.name, [(entity["navn"], number)]):
                return entity, []
        found = self._get(ENTITIES_URL, {"navn": query.name, "size": 50}) or {}
        entities = {e["organisasjonsnummer"]: e
                    for e in (found.get("_embedded") or {}).get("enheter") or []}
        matches = best_matches(query.name, [(e["navn"], n) for n, e in entities.items()])
        if len(matches) > 1:
            return None, [f"{entities[n]['navn']} ({n})" for n in matches]
        return (entities[matches[0]] if matches else None), []

    def lookup(self, query: ParentQuery) -> RouteResult:
        result = RouteResult()
        entity, result.ambiguous = self._entity(query)
        if entity is None:
            if not result.ambiguous:
                result.notes.append("Brønnøysund: no Norwegian entity of exactly that name")
            return result
        number, name = entity["organisasjonsnummer"], entity["navn"]
        url = ACCOUNTS_URL.format(number=number)
        records = self._get(url, {"regnskapstype": "KONSERN"}) or []
        records = [r for r in records if r.get("regnskapstype") == "KONSERN"
                   and (r.get("virksomhet") or {}).get("organisasjonsnummer") == number]
        if not records:
            result.notes.append(f"Brønnøysund has no group accounts for {name} ({number})")
            return result
        records.sort(key=lambda r: r["regnskapsperiode"]["tilDato"], reverse=True)
        url = f"{url}?regnskapstype=KONSERN"
        result.matched_name = name
        result.years = [_year(r, name, url) for r in records[:KEPT_YEARS]]
        result.sources.append(Source(name="brreg", url=ENTITY_PAGE.format(number=number)))
        try:
            years = self._get(YEARS_URL.format(number=number)) or []
            ends = {y.period_end.year: y.period_end for y in result.years}
            for year in sorted(years, reverse=True)[:KEPT_YEARS]:
                result.documents.append(GroupDocument(
                    title=f"{name}: annual accounts {year} as filed (PDF, in Norwegian or English)",
                    url=PDF_URL.format(number=number, year=year),
                    period_end=ends.get(int(year))))
        except (httpx.HTTPError, ValueError, TypeError):
            result.notes.append("the list of accounts PDFs couldn't be read")
        return result


def lookup(query: ParentQuery, *, cache=None, http: httpx.Client | None = None) -> RouteResult:
    own = http is None
    register = Brreg(cache=cache, http=http)
    try:
        return register.lookup(query)
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as e:
        return RouteResult(notes=[f"Brønnøysund lookup failed: {type(e).__name__}"], failed=True)
    finally:
        if own:
            register.http.close()
