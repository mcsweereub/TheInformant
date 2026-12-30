"""Read every PDF accounts filing for the company's reasons, one model call each, and the
newest parent group accounts for the parent's (kept apart: llm/parent_reasons.py).

What is cached per document (filings never change): the narrative pages' text and the model's
records. The checks in llm/reasons.py run again from the cache on every lookup, so a better
check applies to old readings without another download, OCR pass or model call.
"""

from __future__ import annotations

from collections.abc import Callable

from ..llm.backends.base import CompleteFn
from ..llm.parent_reasons import PARENT_PROMPT, ParentExtraction, check_parent_reasons
from ..llm.reasons import (
    REASONS_PROMPT,
    ReasonsExtraction,
    check_reasons,
    compact,
    drop_boilerplate,
    pages_message,
    rank,
)
from ..schema import AccountsRead, Driver, FinancialPeriod, ParentDriver
from .accounts_pdf import narrative_document
from .scan_backfill import Filing

VERSION = 3  # bump when the pages taken or the prompt change, so filings are read again
PARENT_VERSION = 2  # the same, for a parent's group accounts
# The earlier versions that took the same pages: their page text is reused, so only the model
# is asked again. Point these at nothing (0) when the choice or reading of pages changes.
SAME_PAGES_AS = 2
PARENT_SAME_PAGES_AS = 1
MAX_PARENT_FILINGS = 3  # these run to 100 scanned pages; each explains its year and the one before
MAX_DROP_NOTES = 4


def _read(filing: Filing, key: str, label: str, company_name: str, prompt: str, schema,
          complete: CompleteFn, cache, say: Callable[[str], None], header: str = "",
          older_key: str = "", pages_of=None) -> tuple[dict | None, list[str]]:
    """The cached or fresh reading of one filing: {"pages", "records", ...}, or None.
    `older_key`: an earlier reading whose page text still serves (only the prompt has changed).
    `pages_of`: chooses the pages in place of narrative_document, same result shape."""
    held = cache.get(key) if cache is not None else None
    if held and held.get("records") is not None:
        return held, []
    if not held and cache is not None and (older := cache.get(older_key)) and older.get("pages"):
        held = {k: older[k] for k in ("pages", "notes", "method", "note_pages")}
        held["notes"] = [n for n in held["notes"] if not n.startswith("too long to send whole")]
    if not held or not held.get("pages"):
        pages, notes, method = pages_of() if pages_of else narrative_document(
            filing.load(), cache=cache, cache_key=filing.key, progress=say)
        if not any(p.text.strip() for p in pages):
            return None, [f"{label}: " + (notes[-1] if notes else "no text could be read")]
        held = {"pages": [[p.number, p.text] for p in pages], "notes": notes, "method": method,
                "note_pages": [p.number for p in pages if "turnover_note" in p.topics]}
        if cache is not None:
            cache.put(key, held)  # keep the OCR even if the call below fails

    message, sent = pages_message(company_name, filing.made_up,
                                  [(n, t) for n, t in held["pages"]], tuple(held["note_pages"]),
                                  header=header)
    say(f"Asking why results changed: {label}")
    c = complete(prompt, message, schema)
    if c.data is None:
        return None, [f"{label}: reasons not read: {c.notes[-1] if c.notes else 'no result'}"]
    if len(sent) < len(held["pages"]):
        held["notes"] = held["notes"] + [f"too long to send whole: {len(held['pages']) - len(sent)} "
                                         "page(s) left out"]
    data = c.data.model_dump(mode="json")
    held = {**held, "pages": [list(p) for p in sent], "model": c.model,
            "records": data.pop("reasons"), "about": data}  # "about": the filing as a whole
    if cache is not None:
        cache.put(key, held)
    return held, []


def read_reasons(filings: list[Filing], company_name: str, complete: CompleteFn, *, cache=None,
                 periods: list[FinancialPeriod] = (), progress: Callable[[str], None] | None = None,
                 names_person: Callable[[str], bool] | None = None,
                 ) -> tuple[list[Driver], list[AccountsRead], list[str]]:
    """(reasons, the filings that were read, notes) from `filings`, newest first."""
    say = progress or (lambda _: None)
    drivers: list[Driver] = []
    read: list[AccountsRead] = []
    notes: list[str] = []
    dropped: list[str] = []
    for n, filing in enumerate(filings, 1):
        say(f"Reasons: accounts to {filing.made_up} ({n} of {len(filings)})")
        try:
            held, problems = _read(filing, f"{filing.key}#reasons{VERSION}",
                                   f"accounts to {filing.made_up}", company_name, REASONS_PROMPT,
                                   ReasonsExtraction, complete, cache, say,
                                   older_key=f"{filing.key}#reasons{SAME_PAGES_AS}")
            notes += problems
            if held is None:
                continue
            records = ReasonsExtraction.model_validate({"reasons": held["records"]}).reasons
        except Exception as e:  # one bad filing must not lose the others
            notes.append(f"accounts to {filing.made_up}: reasons not read: {e}")
            continue
        checked = check_reasons(records, [(n_, t) for n_, t in held["pages"]], filing.made_up,
                                filing.url, periods)
        _leave_out_people(checked, names_person)
        dropped += [f"{filing.made_up} {why}" for why in checked.dropped]
        notes += [f"accounts to {filing.made_up}: {note}" for note in held.get("notes", [])]
        read.append(AccountsRead(period_end=filing.made_up, url=filing.url, method=held["method"],
                                 pages=len(held["pages"]), dropped=len(checked.dropped)))
        drivers += checked.drivers
    drivers, boilerplate = _without_boilerplate(drivers, read, periods)
    drivers = _without_repeats(drivers, read)
    notes += _dropped_note(dropped + boilerplate)
    return drivers, read, notes


def _leave_out_people(checked, names_person: Callable[[str], bool] | None) -> None:
    """The prompt forbids naming anyone; this is the check. The dropped note doesn't repeat
    the name."""
    if names_person is None:
        return
    kept = []
    for d in checked.drivers:
        words = [d.measure, d.explanation, *(c.quote for c in d.citations)]
        if getattr(d, "part", None):
            words.append(d.part)
        if getattr(d, "membership", None):
            words.append(d.membership.quote)
        if any(names_person(w) for w in words):
            checked.dropped.append("a reason: it names an individual")
        else:
            kept.append(d)
    checked.drivers = kept


def _without_boilerplate(drivers: list, read: list[AccountsRead], periods: list[FinancialPeriod],
                         ) -> tuple[list, list[str]]:
    """The reasons left once repeated sentences go, and why each of those went. Each filing's
    dropped count is raised to match."""
    kept, gone = drop_boilerplate(drivers, periods)
    for d in gone:
        for r in read:
            if r.url == d.citations[0].source:
                r.dropped += 1
                break
    return kept, [f"{d.period_end} {d.measure}: the same words are given for another year too" for d in gone]


def _dropped_note(dropped: list[str], what: str = "reason(s)") -> list[str]:
    if not dropped:
        return []
    more = f"; and {len(dropped) - MAX_DROP_NOTES} more" if len(dropped) > MAX_DROP_NOTES else ""
    return [f"dropped {len(dropped)} {what} that failed a check: "
            + "; ".join(dropped[:MAX_DROP_NOTES]) + more]


def read_parent_reasons(filings: list[Filing], company_name: str, complete: CompleteFn, *,
                        cache=None, periods: list[FinancialPeriod] = (), previous_names: list[str] = (),
                        progress: Callable[[str], None] | None = None,
                        names_person: Callable[[str], bool] | None = None,
                        ) -> tuple[list[ParentDriver], list[AccountsRead], list[str]]:
    """The parent's reasons from its group accounts filed on `company_name`'s record, newest
    first; `made_up` is the year the register files each one under. Same result shape as
    read_reasons, but nothing here is ever the company's own."""
    say = progress or (lambda _: None)
    drivers: list[ParentDriver] = []
    read: list[AccountsRead] = []
    notes: list[str] = []
    dropped: list[str] = []
    for n, filing in enumerate(filings, 1):
        label = f"parent's group accounts for {filing.made_up}"
        say(f"Reasons: {label} ({n} of {len(filings)})")
        header = (f"Subsidiary: {company_name}\nFiled for the subsidiary's year to: "
                  f"{filing.made_up.isoformat()}")
        try:
            held, problems = _read(filing, f"{filing.key}#parentreasons{PARENT_VERSION}", label,
                                   company_name, PARENT_PROMPT, ParentExtraction, complete, cache,
                                   say, header, older_key=f"{filing.key}#parentreasons{PARENT_SAME_PAGES_AS}")
            notes += problems
            if held is None:
                continue
            found = ParentExtraction.model_validate({**held["about"], "reasons": held["records"]})
        except Exception as e:  # one bad filing must not lose the others
            notes.append(f"{label}: reasons not read: {e}")
            continue
        checked = check_parent_reasons(found, [(n_, t) for n_, t in held["pages"]], filing.made_up,
                                       filing.url, [company_name, *previous_names], periods)
        _leave_out_people(checked, names_person)
        dropped += [f"(group, {checked.year_end}) {why}" for why in checked.dropped]
        notes += [f"{label}: {note}" for note in held.get("notes", [])]
        read.append(AccountsRead(period_end=checked.year_end, url=filing.url, method=held["method"],
                                 pages=len(held["pages"]), dropped=len(checked.dropped)))
        drivers += checked.drivers
    # The group's sentences aren't held against the subsidiary's figures.
    drivers, boilerplate = _without_boilerplate(drivers, read, [])
    drivers = _without_repeats(drivers, read)
    notes += _dropped_note(dropped + boilerplate, "group reason(s)")
    return drivers, read, notes


def _without_repeats(drivers: list, read: list[AccountsRead]) -> list:
    """Newest year first, and the clearest reasons first within a year. Where a year's own accounts and a later look back both explain a
    measure, only the year's own accounts are kept."""
    own_url = {r.period_end: r.url for r in read}
    def about(d) -> tuple:  # a parent explains the same measure for several divisions
        return d.period_end, compact(d.measure), compact(getattr(d, "part", None) or "")

    explained = {about(d) for d in drivers if d.citations[0].source == own_url.get(d.period_end)}
    kept = [d for d in drivers
            if d.citations[0].source == own_url.get(d.period_end)
            or about(d) not in explained]
    return sorted(sorted(kept, key=rank), key=lambda d: d.period_end, reverse=True)
