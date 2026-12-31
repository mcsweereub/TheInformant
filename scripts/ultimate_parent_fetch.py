"""Download the latest accounts of real subsidiaries, to measure the parent-sentence rules.

    uv run python scripts/ultimate_parent_fetch.py DATA_DIR NUMBER[,NUMBER...]

No API key: the public filing-history pages of find-and-update.company-information.service.gov.uk.
Writes DATA_DIR/<number>.pdf or .xhtml (where the filing has tags) and <number>.psc.html.
Already-downloaded files are skipped.
"""

from __future__ import annotations

import html
import re
import sys
import time
from pathlib import Path

import httpx

BASE = "https://find-and-update.company-information.service.gov.uk"
UA = {"User-Agent": "personal-research-bench/0.1"}
PAUSE = 1.5


def main() -> None:
    data = Path(sys.argv[1])
    data.mkdir(parents=True, exist_ok=True)
    with httpx.Client(headers=UA, timeout=180, follow_redirects=True) as client:
        for number in sys.argv[2].split(","):
            try:
                fetch(client, data, number)
            except (httpx.HTTPError, OSError) as e:
                print(number, "failed:", type(e).__name__, e)
            time.sleep(PAUSE)


def fetch(client: httpx.Client, data: Path, number: str) -> None:
    psc = data / f"{number}.psc.html"
    if not psc.exists():
        r = client.get(f"{BASE}/company/{number}/persons-with-significant-control")
        psc.write_text(r.text, encoding="utf-8")
        time.sleep(PAUSE)
    if (data / f"{number}.pdf").exists() or (data / f"{number}.xhtml").exists():
        return
    r = client.get(f"{BASE}/company/{number}/filing-history", params={"category": "accounts"})
    r.raise_for_status()
    for row in re.findall(r"<tr.*?</tr>", r.text, re.S):
        links = [html.unescape(h) for h in re.findall(r'href="([^"]+)"', row)]
        text = " ".join(html.unescape(re.sub("<[^>]+>", " ", row)).split())
        if " AA " not in text or "made up to" not in text:
            continue
        xhtml = next((h for h in links if "format=xhtml" in h), None)
        pdf = next((h for h in links if "format=pdf" in h), None)
        link, ext = (xhtml, "xhtml") if xhtml else (pdf, "pdf")
        if link is None:
            continue
        time.sleep(PAUSE)
        got = client.get(BASE + link)
        if got.status_code != 200 or (ext == "pdf" and not got.content.startswith(b"%PDF")):
            print(number, "no document: status", got.status_code)
            return
        (data / f"{number}.{ext}").write_bytes(got.content)
        print(number, ext, len(got.content), text[:120])
        return
    print(number, "no accounts found on the first page of filings")


if __name__ == "__main__":
    main()
