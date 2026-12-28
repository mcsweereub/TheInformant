"""A random sample of UK subsidiaries and their latest iXBRL accounts, with no key.

    uv run python scripts/group_note_sample/sample.py ZIP_DIR OUT_DIR

Filings are taken from the daily accounts files (download_zips.py) in a seeded random order.
A company counts as a subsidiary if its public persons-with-significant-control page shows an
active corporate owner with more than half the shares or votes, or the right to appoint the
board. That test never looks at the accounts, so it can't favour notes the pattern finds.

Two samples: "any" (all filings) and "large" (filings of 200 kB or more, where the notes this
reader is for are most often found). OUT_DIR/<sample>/<number>/accounts.html plus
OUT_DIR/sample.json.
"""

from __future__ import annotations

import json
import random
import sys
import time
import zipfile
from pathlib import Path

import httpx
from bs4 import BeautifulSoup

URL = ("https://find-and-update.company-information.service.gov.uk/company/"
       "{}/persons-with-significant-control")
SEED = 357
SAMPLES = {"any": (50, 0), "large": (30, 200_000)}  # (how many, smallest filing)
CONTROL = ("50-to-75", "75-to-100", "right-to-appoint-and-remove")


def corporate_owner(page: str) -> str | None:
    soup = BeautifulSoup(page, "html.parser")
    for block in soup.select(".appointments-list > div"):
        status = block.find(id=lambda i: i and i.startswith("psc-status-tag"))
        if status is None or status.get_text(strip=True) != "Active":
            continue
        if block.find(id=lambda i: i and i.startswith("psc-legal-form")) is None:
            continue  # a person
        if block.find(id=lambda i: i and i.startswith("psc-noc") and any(c in i for c in CONTROL)):
            name = block.find(id=lambda i: i and i.startswith("psc-name"))
            return name.get_text(" ", strip=True)
    return None


def main() -> None:
    zips = {p: zipfile.ZipFile(p) for p in sorted(Path(sys.argv[1]).glob("*.zip"))}
    out = Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    filings: dict[str, tuple[Path, zipfile.ZipInfo]] = {}
    for path, z in zips.items():  # oldest first, so the latest filing wins
        for info in z.infolist():
            number = info.filename.split("_")[2]
            if number.isalnum() and len(number) == 8:
                filings[number] = (path, info)

    state = out / "sample.json"
    done = json.loads(state.read_text()) if state.exists() else {"owners": {}, "samples": {}}
    owners: dict[str, str | None] = done["owners"]
    with httpx.Client(headers={"User-Agent": "personal-research-bench/0.1"}, timeout=60,
                      follow_redirects=True) as client:
        for sample, (want, smallest) in SAMPLES.items():
            frame = sorted(n for n, (_, i) in filings.items() if i.file_size >= smallest)
            random.Random(f"{SEED}-{sample}").shuffle(frame)
            picked, looked = [], 0
            taken = {p["number"] for s in done["samples"].values() for p in s["picked"]}
            for number in frame:
                if len(picked) >= want:
                    break
                if sample != "any" and number in taken:
                    continue
                looked += 1
                if number not in owners:
                    r = client.get(URL.format(number))
                    time.sleep(1.0)
                    if r.status_code != 200:
                        print(number, "PSC page", r.status_code, flush=True)
                        if r.status_code == 429:
                            time.sleep(120)
                        continue
                    owners[number] = corporate_owner(r.text)
                if owners[number] is None:
                    continue
                path, info = filings[number]
                folder = out / sample / number
                folder.mkdir(parents=True, exist_ok=True)
                (folder / "accounts.html").write_bytes(zips[path].read(info))
                picked.append({"number": number, "psc_owner": owners[number],
                               "file": info.filename, "bytes": info.file_size})
                done["samples"][sample] = {"looked": looked, "frame": len(frame), "picked": picked}
                state.write_text(json.dumps(done, indent=1))
            done["samples"][sample] = {"looked": looked, "frame": len(frame), "picked": picked}
            state.write_text(json.dumps(done, indent=1))
            print(sample, len(picked), "subsidiaries from", looked, "companies looked at", flush=True)


if __name__ == "__main__":
    main()
