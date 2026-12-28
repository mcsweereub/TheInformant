"""Read every PDF accounts filing for the company's reasons, one model call each.

What is cached per document (filings never change): the narrative pages' text and the model's
records. The checks in llm/reasons.py run again from the cache on every lookup, so a better
check applies to old readings without another download, OCR pass or model call.
"""

from __future__ import annotations

from collections.abc import Callable

from ..llm.backends.base import CompleteFn
from ..llm.reasons import (
    REASONS_PROMPT,
    ReasonsExtraction,
    check_reasons,
    compact,
    pages_message,
)
from ..schema import AccountsRead, Driver, FinancialPeriod
from .accounts_pdf import narrative_document
from .scan_backfill import Filing

VERSION = 1  # bump when the pages taken or the prompt change, so filings are read again
MAX_DROP_NOTES = 4


def _key(filing: Filing) -> str:
    return f"{filing.key}#reasons{VERSION}"


def _read(filing: Filing, company_name: str, complete: CompleteFn, cache,
          say: Callable[[str], None]) -> tuple[dict | None, list[str]]:
    """The cached or fresh reading of one filing: {"pages", "records", ...}, or None."""
    held = cache.get(_key(filing)) if cache is not None else None
    if held and held.get("records") is not None:
        return held, []
    if not held or not held.get("pages"):
        pages, notes, method = narrative_document(filing.load(), cache=cache, cache_key=filing.key,
                                                  progress=say)
        if not any(p.text.strip() for p in pages):
            return None, [f"accounts to {filing.made_up}: " + (notes[-1] if notes else "no text could be read")]
        held = {"pages": [[p.number, p.text] for p in pages], "notes": notes, "method": method,
                "note_pages": [p.number for p in pages if "turnover_note" in p.topics]}
        if cache is not None:
            cache.put(_key(filing), held)  # keep the OCR even if the call below fails

    message, sent = pages_message(company_name, filing.made_up,
                                  [(n, t) for n, t in held["pages"]], tuple(held["note_pages"]))
    say(f"Asking why results changed in the year to {filing.made_up}")
    c = complete(REASONS_PROMPT, message, ReasonsExtraction)
    if c.data is None:
        return None, [f"accounts to {filing.made_up}: reasons not read: "
                      f"{c.notes[-1] if c.notes else 'no result'}"]
    if len(sent) < len(held["pages"]):
        held["notes"] = held["notes"] + [f"too long to send whole: {len(held['pages']) - len(sent)} "
                                         "page(s) left out"]
    held = {**held, "pages": [list(p) for p in sent], "model": c.model,
            "records": [r.model_dump(mode="json") for r in c.data.reasons]}
    if cache is not None:
        cache.put(_key(filing), held)
    return held, []


def read_reasons(filings: list[Filing], company_name: str, complete: CompleteFn, *, cache=None,
                 periods: list[FinancialPeriod] = (), progress: Callable[[str], None] | None = None,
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
            held, problems = _read(filing, company_name, complete, cache, say)
            notes += problems
            if held is None:
                continue
            records = ReasonsExtraction.model_validate({"reasons": held["records"]}).reasons
        except Exception as e:  # one bad filing must not lose the others
            notes.append(f"accounts to {filing.made_up}: reasons not read: {e}")
            continue
        checked = check_reasons(records, [(n_, t) for n_, t in held["pages"]], filing.made_up,
                                filing.url, periods)
        dropped += [f"{filing.made_up} {why}" for why in checked.dropped]
        notes += [f"accounts to {filing.made_up}: {note}" for note in held.get("notes", [])]
        read.append(AccountsRead(period_end=filing.made_up, url=filing.url, method=held["method"],
                                 pages=len(held["pages"]), dropped=len(checked.dropped)))
        drivers += checked.drivers
    drivers = _without_repeats(drivers, read)
    if dropped:
        more = f"; and {len(dropped) - MAX_DROP_NOTES} more" if len(dropped) > MAX_DROP_NOTES else ""
        notes.append(f"dropped {len(dropped)} reason(s) that failed a check: "
                     + "; ".join(dropped[:MAX_DROP_NOTES]) + more)
    return drivers, read, notes


def _without_repeats(drivers: list[Driver], read: list[AccountsRead]) -> list[Driver]:
    """Newest year first. Where a year's own accounts and a later look back both explain a
    measure, only the year's own accounts are kept."""
    own_url = {r.period_end: r.url for r in read}
    explained = {(d.period_end, compact(d.measure)) for d in drivers
                 if d.citations[0].source == own_url.get(d.period_end)}
    kept = [d for d in drivers
            if d.citations[0].source == own_url.get(d.period_end)
            or (d.period_end, compact(d.measure)) not in explained]
    return sorted(kept, key=lambda d: d.period_end, reverse=True)
