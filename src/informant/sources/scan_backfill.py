"""Read every scanned filing of a company and turn them into one row of figures per year,
each figure marked verified or not.

The decision rules mirror what was measured (../bench/run.py, combo.py), plus the cross-year
check, which the bench only scored in evaluate.py and never applied to its output.
No LLM is involved.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date

from ..sectors import NOT_APPLICABLE, Sector
from .scan_ocr import (
    RAPID_WIDTH,
    PageRef,
    ScanPdf,
    Word,
    find_pages,
    rapid_available,
    rapid_words,
    release_rapid,
    resize_width,
    tesseract_words,
    words_with_inverted_boxes,
)
from .scan_sofa import parse_sofa
from .scan_table import STATEMENT_OF, Row, Table, figures_from, parse_number, parse_table, pick

VERSION = 17  # bump when the reading rules change, so cached readings are redone
# The headline figures to look for on each statement, by kind of company.
WANTED = {
    None: {"pl": ("turnover", "profit_before_tax"), "bs": ("net_assets", "cash"), "cf": ()},
    "bank": {"pl": ("total_income", "profit_before_tax"), "bs": ("net_assets", "customer_deposits"), "cf": ()},
    "insurer": {"pl": ("insurance_revenue", "gross_written_premiums", "profit_before_tax"),
                "bs": ("net_assets",), "cf": ()},
}
# A charity: its Statement of Financial Activities is read in place of a profit and loss account.
CHARITY = {"sofa": ("charity_income", "charity_net_income"), "bs": ("net_assets", "cash"), "cf": ()}
SCHEMA_FIELD = {"profit_after_tax": "profit_loss"}
# No UK company's accounts hold a figure this large, so one that does is a misread (a wrong unit,
# usually). Customers' deposits are higher: the largest banks pass a trillion.
IMPLAUSIBLE = 1e12
IMPLAUSIBLE_DEPOSITS = 5e12
# psm 4 and 6 share a recogniser: their agreeing proves nothing. Order = order of preference.
ENGINES = ("tess4", "tess6", "rapid")


@dataclass
class Filing:
    made_up: date
    filed_on: str | None
    url: str  # public page for the source link
    key: str  # document metadata URL, for the cache
    load: Callable[[], bytes]  # downloads the PDF
    group: bool = False  # Companies House lists it as group accounts


# --- reading one filing with one engine ---------------------------------------------------------


def currency_of(words: list[Word]) -> str:
    """The rules don't convert currencies, so at least don't call euros or dollars pounds."""
    tokens = [w.text for w in words]
    # Headings such as "USD'000" over the columns: at least two, and more than the pound ones.
    headed = {code: sum(bool(re.fullmatch(rf"\(?({signs})[’'`]?(000s?|m|million)?\)?[.:]?", t)) for t in tokens)
              for code, signs in (("GBP", "GBP|£"), ("USD", r"USD|US\$|\$"), ("EUR", "EUR|€"))}
    foreign = max(("USD", "EUR"), key=headed.get)
    coded = sum(bool(re.match(r"\(?(USD|EUR)[’'`]?(000|m)", t)) for t in tokens)
    if headed[foreign] >= 2 and headed[foreign] > headed["GBP"] and coded:
        return foreign
    if any("£" in t for t in tokens):
        return "GBP"
    for code, pattern in (("EUR", r"\(?€[’'`]?(000|m)?"), ("USD", r"\(?(US)?\$[’'`]?(000|m)?")):
        if any(re.fullmatch(pattern, t) for t in tokens):
            return code
    return "GBP"


def _table(pdf: ScanPdf, ref: PageRef, engine: str, wanted: tuple[str, ...], parse=parse_table):
    """The table on a page, or on one half of a sideways page (see scan_ocr.choose)."""
    img = pdf.image(ref) if isinstance(ref, int) else pdf.image(ref[0], ref[1])
    if img is None:
        return None, []
    if engine == "rapid":
        img = resize_width(img, RAPID_WIDTH)
        words = rapid_words(img)
        return parse(words, img.width, img.height), words
    psm = 4 if engine == "tess4" else 6
    words = tesseract_words(img, psm)
    table = parse(words, img.width, img.height)
    # White-on-black boxes hide units and column headings ("Statutory"), so where a page
    # has them, read inside them too.
    more = words_with_inverted_boxes(img, psm)
    if more is not None:
        second = parse(more, img.width, img.height)
        if second is not None and (table is None or not wanted or any(pick(second, f) for f in wanted)):
            return second, more
    return table, words


def _join(first: Table, second: Table) -> Table:
    """One table from two pages of the same account: the second page's rows go underneath,
    in the first page's columns."""
    index = {name: i for i, (_, name) in reversed(list(enumerate(first.columns)))}
    below = max((r.y for r in first.rows), default=0.0) + 1
    rows = [Row(r.label, {index[second.columns[c][1]]: v for c, v in r.values.items()
                          if second.columns[c][1] in index}, below + r.y) for r in second.rows]
    return Table(first.columns, first.unit or second.unit, first.rows + rows, first.header_y,
                 first.unsure or second.unsure, (first if first.unit else second).unit_stated)


def _neighbour(pdf: ScanPdf, ref: PageRef, step: int) -> PageRef | None:
    """The page before or after; beside a half page that is its other half."""
    if not isinstance(ref, int):
        number, side, unsure = ref
        if side is not None and 0 <= side + step <= 1:
            return [number, side + step, unsure]
        ref = number
    return ref + step if 0 <= ref + step < len(pdf) else None


def _other_half(pdf: ScanPdf, ref: PageRef, engine: str, table: Table, words: list[Word]):
    """An insurer's statutory profit and loss account is a technical account (premiums) and a
    non-technical account (profit before tax), often on two pages. Returns the joined table and
    both pages' words; the arguments unchanged if this page isn't one half of such a pair."""
    text = " ".join(w.text for w in words).lower()
    if "non-technical" in text:
        step, needed = -1, ("insurance_revenue", "gross_written_premiums")
    elif "technical account" in text:
        step, needed = 1, ("profit_before_tax",)
    else:
        return table, words
    beside = _neighbour(pdf, ref, step)
    if any(pick(table, f) for f in needed) or beside is None:
        return table, words
    other, more = _table(pdf, beside, engine, needed)
    if other is None or not any(pick(other, f) for f in needed):
        return table, words
    first, second = (table, other) if step == 1 else (other, table)
    return _join(first, second), words + more


def read_filing(pdf: ScanPdf, pages: dict[str, list[int]], engine: str,
                sector: Sector | None = None) -> dict:
    """{"currency": "GBP", "readings": {"turnover/cur": {...}, ...}}"""
    tables, page_of, seen = {}, {}, []
    # With a Statement of Financial Activities, no page is read as a profit and loss account:
    # a charity's income must not come out as turnover.
    charity = not sector and bool(pages.get("sofa"))
    headlines = CHARITY if charity else WANTED[sector]
    for statement, wanted in headlines.items():
        for ref in pages.get(statement, [])[:2]:
            table, words = (_table(pdf, ref, engine, wanted, parse_sofa) if statement == "sofa"
                            else _table(pdf, ref, engine, wanted))
            if table is None:
                continue
            if not isinstance(ref, int) and ref[2]:
                table.unsure = True  # may be the parent company's, not the group's
            if statement == "pl" and sector == "insurer":
                table, words = _other_half(pdf, ref, engine, table, words)
            good = not wanted or any(pick(table, f) for f in wanted)
            if statement not in tables or good:
                number = ref if isinstance(ref, int) else ref[0]
                tables[statement], page_of[statement] = table, number + 1
            if good:
                seen.extend(words)
                break
    readings = {}
    for (name, slot), f in figures_from(tables).items():
        value = f.value if f.value is not None and f.value == f.value else None  # NaN: no unit
        readings[f"{name}/{slot}"] = {"value": value, "raw": f.raw, "checks": f.checks,
                                      "failed": f.failed, "page": page_of.get(STATEMENT_OF[name]),
                                      "unsure": f.unsure, "unit_stated": f.unit_stated,
                                      "unit_doubt": f.unit_doubt, "calculated": f.calculated,
                                      "lost_point": f.lost_point, "unit": f.unit}
    currency = currency_of(seen)
    if currency == "GBP" and not any("£" in w.text for w in seen):
        for reading in readings.values():  # no pound sign anywhere: may not be pounds at all
            reading["unsure"] = True
    return {"currency": currency, "readings": readings}


# --- choosing between engines and between filings ----------------------------------------------


def same(a: float | None, b: float | None) -> bool:
    return a is not None and b is not None and abs(a - b) <= 1e-6 * abs(b) + 1


def digits(reading: dict) -> str:
    return "".join(ch for ch in str(reading.get("raw", "")) if ch.isdigit())


def printed_step(reading: dict) -> float:
    """What one unit of the last printed digit is worth: 100,000 for "31.4" in £m."""
    parsed = parse_number(str(reading.get("raw", "")).rstrip("~"))
    if not parsed or not parsed[0] or not reading["value"]:
        return 0.0
    return abs(reading["value"] / parsed[0]) * 10 ** -parsed[1]


def agree(a: dict, b: dict) -> bool:
    """The same figure, allowing for one being printed more coarsely (£m against £000)."""
    if a["value"] is None or b["value"] is None:
        return False
    return same(a["value"], b["value"]) or \
        abs(a["value"] - b["value"]) <= 0.5 * max(printed_step(a), printed_step(b))


def passed(reading: dict | None) -> bool:
    return bool(reading and reading["value"] is not None and reading["checks"] and not reading["failed"]
                and not reading.get("unsure"))


def unit_doubted(readings: list[dict]) -> bool:
    """Of readings giving one value: was its unit doubted by one, and stated in the headings
    for none? Another engine or filing repeating a misread unit is not evidence for it."""
    return any(r.get("unit_doubt") for r in readings) and not any(r.get("unit_stated") for r in readings)


def _point_found(reading: dict, others) -> bool:
    """Did another engine read the same digits with the decimal point this one lost?"""
    return bool(reading.get("lost_point")) and any(
        not o.get("lost_point") and digits(o) == digits(reading) and same(o["value"], reading["value"] / 10)
        for o in others)


def _scale_missed(reading: dict, others) -> bool:
    """Did another engine read a larger unit ("$ million") in the column headings, over the same
    digits? A small-print heading is often seen by one engine only."""
    return not reading.get("unit_stated") and reading["value"] is not None and any(
        o.get("unit_stated") and o["value"] is not None and digits(o) == digits(reading)
        and abs(o["value"]) > 100 * abs(reading["value"]) for o in others)


def share_headings(engines: dict[str, dict]) -> dict[str, dict]:
    """One filing's {engine: {"readings": ...}}. A unit one engine read in a page's headings is
    stated for the others that read that page in the same unit: often only one of them sees it."""
    def where(r: dict) -> tuple:
        return r.get("page"), r.get("unit")

    stated = {where(r) for e in engines.values() for r in e["readings"].values()
              if r.get("unit_stated") and r.get("unit")}
    return {name: {**e, "readings": {k: {**r, "unit_stated": True} if where(r) in stated else r
                                     for k, r in e["readings"].items()}}
            for name, e in engines.items()}


def merge_engines(by_engine: dict[str, dict]) -> dict:
    """One filing's readings from several engines, {engine: reading}, for one figure."""
    by_engine = {e: r for e, r in by_engine.items() if not _point_found(r, by_engine.values())}
    by_engine = {e: r for e, r in by_engine.items() if not _scale_missed(r, by_engine.values())}
    merged = _merge_engines(by_engine)
    alike = [r for r in by_engine.values() if same(r["value"], merged["value"])]
    if unit_doubted(alike):
        return {**merged, "unsure": True, "unit_doubt": True, "unit_stated": False}
    if any(r.get("unit_stated") for r in alike):  # one engine read it in the headings
        return {**merged, "unit_stated": True}
    return merged


def _merge_engines(by_engine: dict[str, dict]) -> dict:
    ordered = [(e, by_engine[e]) for e in ENGINES if e in by_engine]
    values = [(e, r) for e, r in ordered if r["value"] is not None]
    if not values:
        return ordered[0][1]
    # Arithmetic cannot see a wrong unit (all rows scale alike). It can see a wrong sign, so a
    # ruled box read as a bracket by one engine doesn't count here.
    if any(len({abs(r["value"]) for _, r in values if digits(r) == digits(o)}) > 1 for _, o in values):
        return {**values[0][1], "checks": [], "failed": ["the engines disagree on the unit"]}
    good = [r for _, r in values if passed(r)]
    if good:
        # Checks can pass on a misread or the wrong column: take the value most of them share.
        support = [sum(same(r["value"], o["value"]) for o in good) for r in good]
        best = good[support.index(max(support))]
        if any(not same(r["value"], best["value"]) and s == max(support)
               for r, s in zip(good, support, strict=True)):
            return {**best, "checks": [], "failed": ["the engines disagree"]}
        return best
    for i, (e1, r1) in enumerate(values):
        for e2, r2 in values[i + 1:]:
            if {e1[:4], e2[:4]} == {"tess", "rapi"} and same(r1["value"], r2["value"]):
                return {**r1, "checks": ["two different OCR engines agree"], "failed": []}
    return values[0][1]


def borrow_units(filings: list[dict]) -> None:
    """`filings` newest first. A page whose unit couldn't be read (shaded header) takes the
    scale from a neighbouring filing that prints the same digits for the same year."""
    for i, filing in enumerate(filings):
        readings = filing["readings"]
        scale = None
        for key, r in readings.items():
            parsed = parse_number(r["raw"]) if r.get("raw") else None
            name, slot = key.split("/")
            # my prior year is the older filing's current year, and the other way round
            j, other = (i + 1, "cur") if slot == "prior" else (i - 1, "prior")
            if r["value"] is not None or not parsed or not parsed[0] or not 0 <= j < len(filings):
                continue
            donor = filings[j]["readings"].get(f"{name}/{other}")
            if donor and donor["value"] is not None and digits(donor) == digits(r) and len(digits(r)) >= 4:
                scale = round(abs(donor["value"] / parsed[0]))
                break
        if not scale:
            continue
        for r in readings.values():
            parsed = parse_number(r["raw"]) if r.get("raw") else None
            if r["value"] is None and parsed:
                r["value"] = parsed[0] * scale


def year_before(d: date) -> date:
    return d.replace(year=d.year - 1, day=28 if (d.month, d.day) == (2, 29) else d.day)


def _attribute(period: dict, shown: list[tuple[str, int, int | None]], filings: list[dict],
               end: date) -> None:
    """Give a year one source: the filing most of its figures came from (on a tie the year's own
    accounts, else the older filing). The pages are that filing's only; a note names the rest."""
    best = max({i for _, i, _ in shown},
               key=lambda i: (sum(j == i for _, j, _ in shown), filings[i]["made_up"] == end, i))
    source = filings[best]
    period.update(currency=source["currency"], source_url=source["url"], filed_on=source["filed_on"],
                  pages=sorted({page for _, i, page in shown if i == best and page}))
    for i in sorted({i for _, i, _ in shown} - {best}):
        names = ", ".join(field for field, j, _ in shown if j == i)
        pages = sorted({page for _, j, page in shown if j == i and page})
        where = f" (page {', '.join(map(str, pages))})" if pages else ""
        period["notes"].append(f"{names} to {end}: from the accounts made up to "
                               f"{filings[i]['made_up']}{where}, not the linked ones")


def combine(filings: list[dict], skip: frozenset[str] = frozenset()) -> tuple[list[dict], set[int]]:
    """`filings` newest first: {"made_up": date, "filed_on", "url", "currency", "readings"}.
    Returns (periods newest first, indexes of filings behind an unverified figure)."""
    cells: dict[tuple[date, str], dict] = {}
    for i, f in enumerate(filings):
        older = filings[i + 1] if i + 1 < len(filings) else None
        adjacent = older is not None and 60 <= (f["made_up"] - older["made_up"]).days <= 550
        prior_end = older["made_up"] if adjacent else year_before(f["made_up"])
        for key, reading in sorted(f["readings"].items()):
            name, slot = key.split("/")
            if name in skip or reading["value"] is None:
                continue
            end = f["made_up"] if slot == "cur" else prior_end
            cells.setdefault((end, name), {})["own" if slot == "cur" else "later"] = (i, reading)

    periods: dict[date, dict] = {}
    doubtful: set[int] = set()
    shown: dict[date, list[tuple[str, int, int | None]]] = {}  # (field, which filing, page)
    for (end, name), cell in sorted(cells.items()):
        own, later = cell.get("own"), cell.get("later")
        note = None
        if own and later and agree(own[1], later[1]):
            # two separate scans print the same figure: keep the more precise printing
            # (but one whose unit isn't in doubt comes first)
            chosen = min((own, later), key=lambda pair: (bool(pair[1].get("unit_doubt")), printed_step(pair[1])))
            verified = True
        elif own and later:
            if passed(later[1]):
                chosen, verified = later, True
                note = f"{name} to {end}: the following year's accounts give a different figure; theirs is used"
            elif passed(own[1]):
                chosen, verified = own, True
            else:
                chosen, verified = own, False
                note = f"{name} to {end}: the following year's accounts show {later[1]['value']:,.0f}"
        else:
            chosen = own or later
            verified = passed(chosen[1])
        verified = verified and not chosen[1].get("unsure")
        alike = [pair[1] for pair in (own, later) if pair and agree(pair[1], chosen[1])]
        if unit_doubted(alike):
            verified = False
            note = (f"{name} to {end}: the statements seem to use different units and the column "
                    "headings don't say which is right")
        elif not any(r.get("unit_stated") for r in alike):
            # a unit picked up elsewhere on the page: only a filing whose headings state it confirms it
            verified = False
        limit = IMPLAUSIBLE_DEPOSITS if name == "customer_deposits" else IMPLAUSIBLE
        if abs(chosen[1]["value"]) >= limit:
            verified = False
            note = f"{name} to {end}: too large to be right; the unit was probably misread"
        period = periods.setdefault(end, {"period_end": end.isoformat(), "unverified": [],
                                          "calculated": [], "notes": []})
        field = SCHEMA_FIELD.get(name, name)
        period[field] = chosen[1]["value"]
        shown.setdefault(end, []).append((field, chosen[0], chosen[1].get("page")))
        if chosen[1].get("calculated"):
            period["calculated"].append(field)
        if note:
            period["notes"].append(note)
        if not verified:
            period["unverified"].append(field)
            doubtful.update(pair[0] for pair in (own, later) if pair)
    for end, period in periods.items():
        _attribute(period, shown[end], filings, end)
    # "notes" and "pages" are not FinancialPeriod fields: the caller moves them to fin.notes.
    return [periods[d] for d in sorted(periods, reverse=True)], doubtful


# --- the whole back-fill ------------------------------------------------------------------------


def backfill(filings: list[Filing], *, cache=None, progress: Callable[[str], None] | None = None,
             sector: Sector | None = None, workers: int | None = None) -> tuple[list[dict], list[str]]:
    """Read all the scanned filings (newest first). `sector` ("bank", "insurer" or None)
    decides which figures are looked for. Returns (periods, notes)."""
    skip = NOT_APPLICABLE[sector]
    # Banks and insurers are read by different rules, so they're cached apart; other
    # companies keep the readings they already have.
    suffix = f"#scan{VERSION}" + (f"-{sector}" if sector else "")
    say = progress or (lambda _: None)
    # capped: each worker is a Tesseract process holding a full page
    workers = workers or max(2, min(12, (os.cpu_count() or 4) - 1))
    notes: list[str] = []
    state: list[dict] = []  # one per filing actually read

    def store(s: dict) -> None:
        if cache is not None:
            cache.put(f"{s['filing'].key}{suffix}", {"pages": s["pages"], "engines": s["engines"]})

    def read(s: dict, engines: list[str]) -> None:
        todo = [e for e in engines if e not in s["engines"]]
        if not todo:
            return
        pdf = ScanPdf(s["filing"].load())
        if s["pages"] is None:
            s["pages"] = find_pages(pdf, workers, sector, s["filing"].group)
        if "rapid" in todo:  # RapidOCR uses all cores itself
            s["engines"]["rapid"] = read_filing(pdf, s["pages"], "rapid", sector)
            todo.remove("rapid")
        with ThreadPoolExecutor(max_workers=max(1, len(todo))) as pool:
            for engine, result in zip(todo, pool.map(lambda e: read_filing(pdf, s["pages"], e, sector), todo),
                                      strict=True):
                s["engines"][engine] = result
        store(s)

    def assemble() -> tuple[list[dict], set[int]]:
        merged = []
        for s in state:
            engines = share_headings(s["engines"])
            keys = sorted({k for result in engines.values() for k in result["readings"]})
            readings = {k: dict(merge_engines({e: r["readings"][k] for e, r in engines.items()
                                               if k in r["readings"]})) for k in keys}
            f = s["filing"]
            first = s["engines"].get("tess4") or next(iter(s["engines"].values()), {})
            merged.append({"made_up": f.made_up, "filed_on": f.filed_on, "url": f.url,
                           "currency": first.get("currency", "GBP"), "readings": readings})
        borrow_units(merged)
        return combine(merged, skip)

    for n, filing in enumerate(filings, 1):
        say(f"Reading scanned accounts to {filing.made_up} ({n} of {len(filings)})")
        cached = cache.get(f"{filing.key}{suffix}") if cache is not None else None
        s = {"filing": filing, "pages": (cached or {}).get("pages"), "engines": (cached or {}).get("engines", {})}
        try:
            read(s, ["tess4", "tess6"])
        except Exception as e:  # one bad filing must not lose the other nine
            notes.append(f"accounts to {filing.made_up} could not be read: {e}")
            continue
        state.append(s)

    periods, doubtful = assemble()
    # The second engine also gets a go at filings where a headline figure wasn't found at all.
    for i, s in enumerate(state):
        found = {key for result in s["engines"].values()
                 for key, reading in result["readings"].items() if reading["value"] is not None}
        charity = not sector and bool((s["pages"] or {}).get("sofa"))
        wanted = [name for names in (CHARITY if charity else WANTED[sector]).values() for name in names]
        if sector == "insurer" and {"insurance_revenue/cur", "gross_written_premiums/cur"} & found:
            # accounts give one top line or the other
            wanted = [n for n in wanted if n not in ("insurance_revenue", "gross_written_premiums")]
        if any(f"{name}/cur" not in found for name in wanted):
            doubtful.add(i)
    if doubtful and rapid_available():
        try:
            for i in sorted(doubtful):
                say(f"Second reading of accounts to {state[i]['filing'].made_up}")
                try:
                    read(state[i], ["rapid"])
                except Exception as e:
                    notes.append(f"second reading of {state[i]['filing'].made_up} failed: {e}")
        finally:  # TheInformantGUI runs for days: don't hold the engine between lookups
            release_rapid()
        periods, _ = assemble()
    return periods, notes
