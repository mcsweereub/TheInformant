"""Does counting balance sheet rows tell a balance sheet from the pages around it?

    uv run --extra scan python scripts/side_by_side/row_test.py DATA_DIR [NUMBER ...]

For every group filing run.py kept the text of: rows found (of 8) on the chosen balance sheet, and
on each page without a balance sheet heading within NEAR pages of it that has at least 3.
"""

import json
import sys
from collections import Counter
from pathlib import Path

from choices import number, pick, rows

from informant.sources import scan_ocr as ocr


def main() -> None:
    real, others = Counter(), Counter()
    for f in sorted((Path(sys.argv[1]) / "texts").glob("*/*.json")):
        saved = json.loads(f.read_text(encoding="utf-8"))
        if not saved["group"] or len(sys.argv) > 2 and f.parent.name not in sys.argv[2:]:
            continue
        chosen, _ = pick(saved)
        if not chosen["bs"]:
            continue
        sheet = number(chosen["bs"][0])
        for (page, _side), text in zip(saved["units"], saved["looks"][-1], strict=True):
            if page == sheet:
                real[rows(text)] += 1
            elif abs(page - sheet) <= ocr.NEAR and not ocr.heading(text, ocr.TOPICS["bs"]) \
                    and len(ocr._NUMBER.findall(text)) >= 12:
                others[rows(text)] += 1
                if rows(text) >= 3:
                    print(f"{f.parent.name}/{f.stem} page {page + 1}: {rows(text)} rows |",
                          " / ".join(x.strip()[:45] for x in text.splitlines() if x.strip())[:130])
    print("on the chosen sheets:", sorted(real.items()), "\non other pages nearby:", sorted(others.items()))


if __name__ == "__main__":
    main()
