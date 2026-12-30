"""Try the page chooser on page texts run.py kept, without reading any page again.

    uv run --extra scan python scripts/side_by_side/choices.py DATA_DIR [NUMBER/MADE_UP ...] [--near N] [--rows N] [--diff]

Prints each group filing's first balance sheet page (from 1; "?" = never shown as checked), its
distance from the income or cash flow statement, how many of the 8 kinds of balance sheet row it
has, and its heading. --near and --rows try other limits than the reader's own; --diff prints only
the filings where that changes the choice.
"""

import json
import sys
from pathlib import Path

from run import option

from informant.sources import scan_group as grp
from informant.sources import scan_ocr as ocr


def rows(text: str) -> int:
    lines = text.splitlines()
    return sum(any(r.search(x) for x in lines) for r in grp._SHEET_ROWS)


def pick(saved: dict) -> tuple[dict, int]:
    """The choice, as find_pages makes it from its first and second looks."""
    looks, args = saved["looks"], (saved["sector"], [tuple(u) for u in saved["units"]], saved["group"])
    chosen = ocr.choose(looks[0], *args)
    if len(looks) > 1:
        for k, refs in ocr.choose(looks[1], *args).items():
            if refs and (not chosen[k] or ocr.is_unsure(chosen[k][0]) and not ocr.is_unsure(refs[0])):
                chosen[k] = refs
    return chosen, len(looks)


def number(ref) -> int:
    return ref if isinstance(ref, int) else ref[0]


def main() -> None:
    near, least, diff = option("--near"), option("--rows"), "--diff" in sys.argv
    args = [a for a in sys.argv[1:] if a != "--diff"]
    folder = Path(args[0]) / "texts"
    files = [folder / f"{r}.json" for r in args[1:]] or sorted(folder.glob("*/*.json"))
    own_near = ocr.NEAR
    for f in files:
        saved = json.loads(f.read_text(encoding="utf-8"))
        chosen, _ = pick(saved)
        if near or least:
            usual = chosen
            ocr.NEAR = int(near or own_near)
            if least:
                ocr.looks_like_balance_sheet = lambda t: rows(t) >= int(least)
            chosen, _ = pick(saved)
            ocr.NEAR, ocr.looks_like_balance_sheet = own_near, grp.looks_like_balance_sheet
            if diff and chosen == usual:
                continue
        elif not saved["group"]:
            continue
        units = [tuple(u) for u in saved["units"]]
        for ref in chosen["bs"][:1]:
            at = units.index((ref, None) if isinstance(ref, int) else (ref[0], ref[1]))
            text = saved["looks"][-1][at]
            gap = min((abs(number(ref) - number(r[0])) for k, r in chosen.items() if k != "bs" and r), default=None)
            print(f"{f.parent.name}/{f.stem} page {number(ref) + 1}{'?' if ocr.is_unsure(ref) else ''} gap {gap}",
                  f"rows {rows(text)} | {ocr.heading(text, ocr.TOPICS['bs'])}")
        if not chosen["bs"]:
            print(f"{f.parent.name}/{f.stem} none")


if __name__ == "__main__":
    main()
