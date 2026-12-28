"""Score a run.py result against the hand-read key.

    uv run python scripts/bank_bench/score.py CACHE_DIR RESULTS_JSON [RESULTS_JSON...]

A figure is "right" or "WRONG", and "verified" or "flagged"; "missing" means none was shown.
Every figure that isn't right and verified is listed, then page finding and checks passed.
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

KEY = json.loads((Path(__file__).parent / "key.json").read_text("utf-8"))["companies"]
FIELDS = {"bank": ("top", "profit_before_tax", "net_assets", "customer_deposits"),
          "insurer": ("top", "profit_before_tax", "net_assets")}


def judge(period: dict, field: str, truth: float | None, unit: float) -> tuple[str, float | None]:
    value = period.get(field)
    if value is None:
        return ("right: none shown" if truth is None else "missing"), None
    good = truth is not None and abs(value - truth * unit) <= max(0.05 * unit, 0.5)
    state = "flagged" if field in period.get("unverified", []) else "verified"
    return f"{'right' if good else 'WRONG'} {state}", value


def main(cache_dir: str, *files: str) -> None:
    results = {}
    for name in files:
        results |= json.loads(Path(name).read_text("utf-8"))
    for number, result in results.items():
        company = KEY[number]
        periods = {p["period_end"][:4]: p for p in result["periods"]}
        print(f"\n== {company['name']} ({result['seconds']} s)")
        totals: dict[str, Counter] = {}
        for year, truths in company["years"].items():
            for field in FIELDS[company["kind"]]:
                source = company["top"] if field == "top" else field
                outcome, value = judge(periods.get(year, {}), source, truths[field], company["unit"])
                totals.setdefault(field, Counter())[outcome] += 1
                if outcome not in ("right verified", "right: none shown"):
                    truth = None if truths[field] is None else truths[field] * company["unit"]
                    print(f"  {year} {field}: {outcome}; read {value}, truth {truth}")
        for field, counts in totals.items():
            print(f"  {field}: {dict(counts)}")
        extra = {(y, f) for y, p in periods.items() for f in p
                 if f in ("total_income", "insurance_revenue", "gross_written_premiums")
                 and f != company["top"] and p[f] is not None}
        for year, field in sorted(extra):
            print(f"  also shown: {year} {field} = {periods[year][field]}")
        pages(cache_dir, number, company)


def pages(cache_dir: str, number: str, company: dict) -> None:
    for date, (pl, bs) in company["pages"].items():
        found = list(Path(cache_dir).glob(f"{number}_{date}_scan*.json"))
        if not found:
            print(f"  {date}: not read")
            continue
        cached = json.loads(found[0].read_text("utf-8"))
        line = []
        for statement, truth in (("pl", pl), ("bs", bs)):
            chosen = [n + 1 for n in cached["pages"].get(statement, [])]
            hit = "first" if chosen[:1] and chosen[0] in truth else \
                "second" if len(chosen) > 1 and chosen[1] in truth else "NO"
            line.append(f"{statement} {hit} (chose {chosen}, truth {truth})")
        checks = Counter()
        for engine, reading in cached["engines"].items():
            for key, r in reading["readings"].items():
                checks.update(f"{engine}: {c}" for c in r["checks"] if key.endswith("/cur"))
                checks.update(f"{engine} FAILED: {c}" for c in r["failed"] if key.endswith("/cur"))
        print(f"  {date}: {'; '.join(line)}")
        print(f"      engines {sorted(cached['engines'])}; current-year checks {dict(checks)}")


if __name__ == "__main__":
    main(*sys.argv[1:])
