"""Download public filings to measure how often a filing's statements use different units.

    uv run python -I -B scripts/unit_check/fetch.py BENCH_FETCH_DIR SAMPLE_DIR OUT_DIR scans|ixbrl

BENCH_FETCH_DIR holds claude-config's research/pdf-accounts/bench/fetch.py; SAMPLE_DIR its
sample/ folder (sample.json: 70 random scanned companies; candidates.json: 300 random FULL,
GROUP and MEDIUM companies). No key: the public Companies House pages, at a gentle pace.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import httpx


def companies(sample: str) -> list[dict]:
    """The 50 random scanned companies and the 20 held out."""
    return [c for name in ("sample.json", "holdout.json")
            for c in json.loads((Path(sample) / name).read_text())["accepted"]]


def main(bench: str, sample: str, out: str, kind: str) -> None:
    sys.path.append(bench)
    from fetch import BASE, UA, accounts_rows

    def get(client: httpx.Client, link: str, target: Path, magic: bytes) -> None:
        time.sleep(0.7)
        r = client.get(BASE + link)
        if r.status_code == 200 and r.content.lstrip().startswith(magic):
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(r.content)
        else:
            print("  failed", r.status_code, link, flush=True)

    with httpx.Client(headers=UA, timeout=180, follow_redirects=True) as client:
        if kind == "scans":
            for company in companies(sample):
                number = company["number"]
                wanted = {f["made_up"] for f in company["filings"]}
                folder = Path(out) / "scans" / number
                if all((folder / f"{d}.pdf").exists() for d in wanted):
                    continue
                try:
                    for row in accounts_rows(client, number, 8):
                        target = folder / f"{row['made_up']}.pdf"
                        if row["made_up"] in wanted and row["pdf"] and not target.exists():
                            get(client, row["pdf"], target, b"%PDF")
                except httpx.HTTPError as e:
                    print(number, e, flush=True)
                print(number, len(list(folder.glob("*.pdf"))), flush=True)
                time.sleep(0.7)
        else:
            done = 0
            for company in json.loads((Path(sample) / "candidates.json").read_text())["candidates"]:
                number = company["number"]
                target = Path(out) / "ixbrl" / f"{number}.xhtml"
                if not target.exists():
                    try:
                        row = next((r for r in accounts_rows(client, number, 1) if r["xhtml"]), None)
                        if row:
                            get(client, row["xhtml"], target, b"<")
                    except httpx.HTTPError as e:
                        print(number, e, flush=True)
                    time.sleep(0.7)
                done += target.exists()
                print(number, done, flush=True)


if __name__ == "__main__":
    main(*sys.argv[1:])
