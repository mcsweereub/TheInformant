"""Which page was each balance sheet read from, and how far is it from the income statement?

    uv run --extra scan python scripts/side_by_side/sheets.py DATA_DIR RESULTS.json [--far N]
        [--montage OUT.png NUMBER/MADE_UP:PAGE ...]

Lists each filing's first choice of page per statement (counting from 1; "?" = never shown as
checked), pages between balance sheet and income statement, and the net assets shown. --far
keeps only filings where that gap is over N. --montage draws several pages side by side.
"""

import json
import sys
from pathlib import Path

from PIL import Image, ImageDraw

from informant.sources.scan_ocr import ScanPdf


def show(ref) -> tuple[int, str]:
    if isinstance(ref, int):
        return ref, str(ref + 1)
    return ref[0], f"{ref[0] + 1}{'' if ref[1] is None else 'LR'[ref[1]]}{'?' if ref[2] else ''}"


def montage(data: Path, out: Path, wanted: list[str]) -> None:
    pictures = []
    for item in wanted:
        ref, page = item.split(":")
        img = ScanPdf((data / "sample" / f"{ref}.pdf").read_bytes()).image(int(page) - 1)
        if img is None:
            print("no picture", item)
            continue
        img = img.convert("L")
        img.thumbnail((760, 1000), Image.LANCZOS)
        framed = Image.new("L", (780, 1030), 255)
        framed.paste(img, (10, 28))
        ImageDraw.Draw(framed).text((10, 6), item, fill=0)
        pictures.append(framed)
    across = min(3, len(pictures))
    sheet = Image.new("L", (780 * across, 1030 * -(-len(pictures) // across)), 255)
    for i, p in enumerate(pictures):
        sheet.paste(p, (780 * (i % across), 1030 * (i // across)))
    out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out)
    print(out.resolve())


def main() -> None:
    args = sys.argv[1:]
    data = Path(args[0])
    if "--montage" in args:
        at = args.index("--montage")
        montage(data, Path(args[at + 1]), args[at + 2:])
        return
    over = int(args[args.index("--far") + 1]) if "--far" in args else None
    for company in json.loads(Path(args[1]).read_text(encoding="utf-8")).values():
        net = {p["period_end"]: (p.get("net_assets"), "net_assets" in p["unverified"]) for p in company["periods"]}
        for ref, filing in company["filings"].items():
            first = {k: show(v[0]) for k, v in filing["pages"].items() if v}
            gap = min((abs(first["bs"][0] - first[k][0]) for k in ("pl", "cf") if k in first and "bs" in first),
                      default=None)
            if over is not None and gap is not None and gap <= over:
                continue
            value, flagged = net.get(ref.split("/")[1], (None, False))
            print(ref, " ".join(f"{k} {v[1]}" for k, v in first.items()), "gap", gap, "net assets",
                  "none" if value is None else f"{value:,.0f}{' ?' if flagged else ''}")


if __name__ == "__main__":
    main()
