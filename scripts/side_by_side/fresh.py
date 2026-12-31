"""Download companies that no rule has been written from, to test the reader on.

    uv run python scripts/side_by_side/fresh.py SAMPLE_DIR DATA_DIR WANTED [CANDIDATES.json]

Takes candidates the research sample never reached (neither accepted nor skipped), group
accounts first, keeping those whose two newest year ends are both PDF-only scans. Writes
DATA_DIR/sample/<number>/*.pdf and DATA_DIR/fresh.json (same shape as sample.json).
CANDIDATES.json is another list to draw from (see draw_groups.py).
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
    sample, data, wanted = Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3])
    listed = Path(sys.argv[4]) if len(sys.argv) > 4 else sample / "candidates.json"
    sys.path[:0] = [str(sample), str(sample.parent / "bench")]
    from fetch import UA
    from fetch_sample import try_company

    seen = set()
    for name in ("sample.json", "holdout.json"):
        got = json.loads((sample / name).read_text(encoding="utf-8"))
        seen |= {c["number"] for c in got["accepted"] + got.get("skipped", [])}
    candidates = json.loads(listed.read_text(encoding="utf-8"))["candidates"]
    candidates = sorted((c for c in candidates if c["number"] not in seen), key=lambda c: c["category"] != "GROUP")
    target = data / "fresh.json"
    state = json.loads(target.read_text(encoding="utf-8")) if target.exists() else {"accepted": [], "skipped": []}
    done = {c["number"] for c in state["accepted"] + state["skipped"]}
    with httpx.Client(headers=UA, timeout=180, follow_redirects=True, event_hooks={"response": [refused]}) as client:
        for c in candidates:
            if len(state["accepted"]) >= wanted:
                break
            if c["number"] in done:
                continue
            try:
                reason, filings = try_company(client, data / "sample", c["number"])
            except Exception as e:  # keep going; record it
                reason, filings = f"error: {type(e).__name__}", []
            if reason == "download failed (200)":  # a fault page, not the company's doing: don't record it
                sys.exit("Companies House isn't serving documents just now (see probe.py). Try again later.")
            if reason == "ok":
                state["accepted"].append({**c, "filings": filings})
            else:
                state["skipped"].append({"number": c["number"], "reason": reason})
            target.write_text(json.dumps(state, indent=1), encoding="utf-8")
            print(len(state["accepted"]), c["number"], c["category"], reason, flush=True)
            time.sleep(5.0)  # faster than this, documents stopped being served after about 40 companies


if __name__ == "__main__":
    main()
