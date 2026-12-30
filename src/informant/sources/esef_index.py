"""Group accounts of an EU-listed parent, from filings.xbrl.org (free, no key), looked up
by LEI.

The site is XBRL International's index of ESEF annual reports, not an official store. It
has no German or Irish filings and some countries lag, so "nothing here" proves nothing.
It was slow (up to 90 seconds) and dropped connections when checked in December 2026, so
requests wait long and are retried.

Figures come from the newest report's xBRL-JSON, which holds that year and the one before.
ESEF tags the consolidated IFRS statements, so these are group figures.
"""

from __future__ import annotations

import json
import time
from datetime import date, datetime, timedelta

import httpx

from ..schema import GroupDocument, Source, utcnow
from .fetchutil import api_client, cached_get
from .parent_match import CONCEPTS, Fact, ParentQuery, RouteResult, group_years

SITE = "https://filings.xbrl.org"
ENTITY_URL = SITE + "/api/entities/{lei}/filings"
NOT_INDEXED = {"DE": "Germany", "IE": "Ireland"}
ATTEMPTS = 2  # each can take the full timeout, and a lookup waits for it
MAX_REPORTS_READ = 5  # enough to get past three quarterly reports
RETRY_WAIT = 5.0  # seconds, doubled each time
STALE_AFTER = timedelta(days=550)  # a year end plus publication time, and some slack
_PLAIN = {"concept", "entity", "period", "unit"}  # any other dimension is a breakdown


def _day(text: str) -> date:
    """The last day a period covers. xBRL-JSON writes its end as the following midnight."""
    moment = datetime.fromisoformat(text)
    if moment.time() == datetime.min.time():
        moment -= timedelta(days=1)
    return moment.date()


def _facts(document: dict, lei: str) -> list[Fact]:
    wanted = {f"ifrs-full:{c}" for concepts in CONCEPTS["IFRS"].values() for c in concepts}
    out = []
    for fact in (document.get("facts") or {}).values():
        d = fact.get("dimensions") or {}
        if (d.get("concept") not in wanted or set(d) - _PLAIN or fact.get("value") is None
                or not str(d.get("entity", "")).endswith(lei)
                or not str(d.get("unit", "")).startswith("iso4217:")
                or "/" in d["unit"].removeprefix("iso4217:")):
            continue
        start, _, end = d["period"].rpartition("/")
        out.append(Fact(concept=d["concept"].split(":")[1],
                        start=datetime.fromisoformat(start).date() if start else None,
                        end=_day(end), value=float(fact["value"]),
                        currency=d["unit"].removeprefix("iso4217:")))
    return out


class EsefIndex:
    def __init__(self, cache=None, http: httpx.Client | None = None) -> None:
        self.cache = cache
        self.http = http or api_client(timeout=120)

    def _get(self, url: str, params: dict | None = None) -> str | None:
        for attempt in range(ATTEMPTS):
            try:
                return cached_get(self.http, self.cache, url, params)
            except httpx.HTTPStatusError as e:
                if e.response.status_code == 404:
                    return None
                raise
            except httpx.TransportError:
                if attempt == ATTEMPTS - 1:
                    raise
                time.sleep(RETRY_WAIT * 2 ** attempt)
        return None

    def lookup(self, query: ParentQuery) -> RouteResult:
        result = RouteResult()
        gap = NOT_INDEXED.get(query.country)
        missing = (f"filings.xbrl.org does not collect filings from {gap}" if gap
                   else "filings.xbrl.org has no annual report for it (the index is incomplete)")
        body = self._get(ENTITY_URL.format(lei=query.lei),
                         {"sort": "-period_end", "page[size]": 20})
        rows = [r["attributes"] for r in (json.loads(body).get("data") or [])] if body else []
        if not rows:
            result.notes.append(missing)
            return result

        rows.sort(key=lambda a: a["period_end"], reverse=True)
        newest_of_year = {}
        for a in rows:  # one per period end: reports are often filed in two languages
            held = newest_of_year.get(a["period_end"])
            if held is None or (a.get("json_url") and not held.get("json_url")):
                newest_of_year[a["period_end"]] = a
        reports = list(newest_of_year.values())
        result.matched_name = query.name
        result.sources.append(Source(name="esef_index", url=ENTITY_URL.format(lei=query.lei)))
        newest = date.fromisoformat(reports[0]["period_end"])
        if utcnow().date() - newest > STALE_AFTER:
            result.notes.append(f"the newest report filings.xbrl.org has is to {newest}; the index "
                                "may have stopped collecting from that country")
        annual = self._annual_figures(reports, query, result)
        if annual:  # the same day and month in other years: the annual reports, not interims
            shown = [a for a in reports if a["period_end"][5:] == annual["period_end"][5:]
                     and a["period_end"] <= annual["period_end"]]
        else:
            shown = reports
            result.notes.append("no annual figures were read, and some reports listed may be "
                                "interim ones; open them to check")
        kind = "annual report" if annual else "report"
        for a in shown[:3]:
            path = a.get("report_url") or a.get("viewer_url") or a.get("package_url")
            if path:
                result.documents.append(GroupDocument(
                    title=f"{query.name}: {kind} (ESEF, filed in {a.get('country')})",
                    url=SITE + path, period_end=date.fromisoformat(a["period_end"]),
                    annual=bool(annual)))
        return result

    def _annual_figures(self, reports: list[dict], query: ParentQuery,
                        result: RouteResult) -> dict | None:
        """Read figures from the newest report that covers a full year. Some companies also
        file quarterly reports, and the index doesn't say which is which."""
        for a in [a for a in reports if a.get("json_url")][:MAX_REPORTS_READ]:
            url = SITE + a["json_url"]
            try:
                figures = self._get(url)
                if figures:
                    result.years = group_years(_facts(json.loads(figures), query.lei), "IFRS",
                                               query.name, url)
            except (httpx.HTTPError, ValueError, KeyError) as e:
                result.notes.append(f"a report's figures couldn't be read: {type(e).__name__}")
                return None
            if result.years:
                return a
        return None


def lookup(query: ParentQuery, *, cache=None, http: httpx.Client | None = None) -> RouteResult:
    if not query.lei:
        return RouteResult(notes=["filings.xbrl.org is searched by LEI, and none was matched"])
    own = http is None
    index = EsefIndex(cache=cache, http=http)
    try:
        return index.lookup(query)
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as e:
        return RouteResult(notes=[f"filings.xbrl.org lookup failed: {type(e).__name__}"], failed=True)
    finally:
        if own:
            index.http.close()
