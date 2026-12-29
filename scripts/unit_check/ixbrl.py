"""The unit (the iXBRL "scale") each statement is printed in, in tagged accounts.

    uv run python -I -B scripts/unit_check/ixbrl.py OUT_DIR

A statement's unit is the commonest scale among the facts tagged with its headline concepts.
Tags give the exact unit, so this measures how often statements legitimately differ.
"""

from __future__ import annotations

import re
import sys
from collections import Counter
from pathlib import Path

CONCEPTS = {
    "pl": {"TurnoverRevenue", "Revenue", "GrossProfitLoss", "OperatingProfitLoss", "CostSales",
           "AdministrativeExpenses", "ProfitLossOnOrdinaryActivitiesBeforeTax", "ProfitLossBeforeTax",
           "ProfitLoss", "TaxTaxCreditOnProfitOrLossOnOrdinaryActivities"},
    "bs": {"NetAssetsLiabilities", "FixedAssets", "CurrentAssets", "NetCurrentAssetsLiabilities",
           "TotalAssetsLessCurrentLiabilities", "CashBankOnHand", "CashBankInHand", "Debtors",
           "Creditors", "PropertyPlantEquipment", "Assets", "Liabilities", "NetAssets"},
}
FACT = re.compile(r"<(?:\w+:)?nonFraction\b([^>]*)>", re.I)


def scales(text: str) -> dict[str, Counter]:
    found = {s: Counter() for s in CONCEPTS}
    for m in FACT.finditer(text):
        attrs = dict(re.findall(r'([\w:]+)\s*=\s*["\']([^"\']*)["\']', m.group(1)))
        name = attrs.get("name", "").split(":")[-1]
        for statement, names in CONCEPTS.items():
            if name in names:
                found[statement][int(attrs.get("scale", "0") or 0)] += 1
    return found


def main(out: str) -> None:
    total, both, differ = 0, 0, []
    shapes: Counter = Counter()
    for path in sorted((Path(out) / "ixbrl").glob("*.xhtml")):
        total += 1
        found = scales(path.read_text("utf-8", errors="replace"))
        if not all(found.values()):
            continue
        both += 1
        pl, bs = (found[s].most_common(1)[0][0] for s in ("pl", "bs"))
        shapes[(pl, bs)] += 1
        if pl != bs:
            differ.append((path.stem, dict(found["pl"]), dict(found["bs"])))
    print(f"{total} filings, {both} with a profit and loss and a balance sheet tagged")
    print("(pl scale, bs scale):", dict(shapes))
    print(f"{len(differ)} differ")
    for item in differ:
        print("  ", *item)


if __name__ == "__main__":
    main(*sys.argv[1:])
