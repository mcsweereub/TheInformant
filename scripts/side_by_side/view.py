"""Look at one page of a filing, and at what the reader makes of it.

    uv run python scripts/side_by_side/view.py DATA_DIR NUMBER/MADE_UP pages RESULTS.json
    uv run --extra scan python scripts/side_by_side/view.py DATA_DIR NUMBER/MADE_UP PAGE [PAGE ...]
        [--rows tess4|tess6|rapid] [--width 1400]

PAGE counts from 1. Writes DATA_DIR/view/<number>_<made_up>_p<PAGE>.png. With --rows, also
prints the top lines the engine read and the table parsed from them.
"""

import json
import sys
from pathlib import Path

from run import cache_ocr

from informant.sources import scan_backfill as back
from informant.sources import scan_ocr as ocr
from informant.sources import scan_table


def take(args: list[str], name: str, default=None):
    if name not in args:
        return default
    i = args.index(name)
    value = args[i + 1]
    del args[i:i + 2]
    return value


def main() -> None:
    args = sys.argv[1:]
    engine, width = take(args, "--rows"), int(take(args, "--width", 1400))
    head = int(take(args, "--head", 14))
    data, ref = Path(args[0]), args[1]
    number, made_up = ref.split("/")
    if args[2] == "pages":
        got = json.loads(Path(args[3]).read_text(encoding="utf-8"))[number]["filings"][ref]
        print({k: [i + 1 for i in v] for k, v in got["pages"].items()})
        return
    cache_ocr(data)
    pdf = ocr.ScanPdf((data / "sample" / number / f"{made_up}.pdf").read_bytes())
    for page in map(int, args[2:]):
        img = pdf.image(page - 1)
        out = data / "view" / f"{number}_{made_up}_p{page}.png"
        out.parent.mkdir(parents=True, exist_ok=True)
        ocr.resize_width(img, width).save(out)
        print(out.resolve(), img.size)
        if not engine:
            continue
        table, words = back._table(pdf, page - 1, engine, ())
        for line in ocr.lines_of(words)[:head]:
            print(f"  {line[0].yc:6.0f}", " ".join(f"{w.text}@{(w.x0 + w.x1) / 2:.0f}" for w in line))
        if table is None:
            print("no table")
            continue
        print("columns", [(round(x), n) for x, n in table.columns], "header_y", round(table.header_y),
              "unit", table.unit, "unsure", table.unsure)
        wanted = {id(r) for name in scan_table.LABELS for r in scan_table.pick(table, name)}
        for row in table.rows:
            if id(row) in wanted:
                print(f"{row.y:6.0f} {row.label[:70]!r:74}", {c: v[2] for c, v in sorted(row.values.items())})


if __name__ == "__main__":
    main()
