"""Run the reasons step on accounts PDFs you already have, without Companies House.

    uv run python -I scripts/reasons_try.py PDF_DIR CACHE_DIR

PDF_DIR holds one company's filings as <made-up date>.pdf. This makes one real Claude Code call
per filing that isn't in CACHE_DIR yet, then prints what a lookup would print.
"""

import sys
import time
from datetime import date
from pathlib import Path

from informant.cache import AccountsCache
from informant.cli.render import _print_reasons
from informant.llm import make_complete
from informant.schema import CompanyProfile, Financials, Identity
from informant.sources.reasons import read_reasons
from informant.sources.scan_backfill import Filing


def main() -> None:
    folder, cache_dir = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    filings = [Filing(date.fromisoformat(p.stem), None, p.as_uri(), p.as_uri(), p.read_bytes)
               for p in sorted(folder.glob("*.pdf"), reverse=True)]
    complete, backend = make_complete()

    def counted(system, user, schema):
        print(f"  [{backend}: {len(user):,} characters sent]", flush=True)
        c = complete(system, user, schema)
        print(f"  [{c.model}: {c.elapsed:.0f} s, {0 if c.data is None else len(c.data.reasons)} record(s)]",
              flush=True)
        return c

    started = time.perf_counter()
    drivers, read, notes = read_reasons(filings, f"Company {folder.name}", counted,
                                        cache=AccountsCache(cache_dir),
                                        progress=lambda m: print(m, flush=True))
    print(f"took {time.perf_counter() - started:.0f} s\n")
    profile = CompanyProfile(query=folder.name, identity=Identity(name=folder.name, company_number=folder.name),
                             financials=Financials(drivers=drivers, accounts_read=read))
    _print_reasons(profile)
    for r in read:
        print(f"read {r.period_end}: {r.method}, {r.pages} page(s), {r.dropped} dropped")
    for note in notes:
        print("note:", note)


if __name__ == "__main__":
    main()
