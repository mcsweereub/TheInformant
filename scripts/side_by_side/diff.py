"""What changed between two runs of run.py: python diff.py BEFORE.json AFTER.json"""

import json
import sys
from pathlib import Path

FIELDS = ("turnover", "total_income", "operating_profit", "profit_before_tax", "profit_loss",
          "net_assets", "cash", "customer_deposits", "insurance_revenue", "gross_written_premiums")


def figures(path: str) -> dict:
    out = {}
    for number, company in json.loads(Path(path).read_text(encoding="utf-8")).items():
        for p in company["periods"]:
            for field in FIELDS:
                if p.get(field) is not None:
                    out[(number, p["period_end"], field)] = (p[field], field not in p["unverified"])
    return out


def main() -> None:
    before, after = figures(sys.argv[1]), figures(sys.argv[2])
    changed = sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))
    for k in changed:
        print("/".join(k), before.get(k), "->", after.get(k))
    print(len(before), "figures before,", len(after), "after,", len(changed), "changed, in companies:",
          sorted({k[0] for k in changed}))


if __name__ == "__main__":
    main()
