"""Download the sampled companies' filings from the public Companies House pages (no key).

    uv run python scripts/side_by_side/fetch.py SAMPLE_DIR OUT_DIR [NUMBER ...]

SAMPLE_DIR is claude-config/research/pdf-accounts/sample. Takes exactly the filings named in
sample.json and holdout.json (or only the companies listed) and writes
OUT_DIR/<number>/<made_up>.pdf. Files already there are skipped.
"""

import json
import sys
import time
from pathlib import Path

import httpx

sys.dont_write_bytecode = True  # don't write into the research folder


def refused(response: httpx.Response) -> None:
    """Asked too fast, the site refuses pages; fetch.accounts_rows would take that for a company
    with no accounts."""
    if response.status_code in (403, 429):
        sys.exit(f"Companies House refused a page ({response.status_code}). Wait a few minutes, then run this again.")


def main() -> None:
    sample, out, only = Path(sys.argv[1]), Path(sys.argv[2]), set(sys.argv[3:])
    sys.path.insert(0, str(sample.parent / "bench"))
    from fetch import BASE, UA, accounts_rows

    companies = []
    for name in ("sample.json", "holdout.json"):
        companies += json.loads((sample / name).read_text(encoding="utf-8"))["accepted"]
    with httpx.Client(headers=UA, timeout=180, follow_redirects=True, event_hooks={"response": [refused]}) as client:
        for c in companies:
            number = c["number"]
            if only and number not in only:
                continue
            want = {f["made_up"] for f in c["filings"]}
            missing = {m for m in want if not (out / number / f"{m}.pdf").exists()}
            if not missing:
                continue
            newest: dict[str, dict] = {}
            for row in accounts_rows(client, number, 8):
                if row["made_up"]:
                    newest.setdefault(row["made_up"], row)
            for made_up in sorted(missing):
                row = newest.get(made_up)
                r = client.get(BASE + row["pdf"]) if row and row["pdf"] else None
                if r is not None and r.url.host == "www.gov.uk":
                    sys.exit("Companies House isn't serving documents just now (see probe.py). Try again later.")
                if r is None or r.status_code != 200 or not r.content.startswith(b"%PDF"):
                    print("MISSING", number, made_up, r.status_code if r is not None else "no link", flush=True)
                    continue
                (out / number).mkdir(parents=True, exist_ok=True)
                (out / number / f"{made_up}.pdf").write_bytes(r.content)
                print("got", number, made_up, len(r.content), flush=True)
                time.sleep(1.0)
            time.sleep(1.0)


if __name__ == "__main__":
    main()
