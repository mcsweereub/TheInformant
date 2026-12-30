"""Is Companies House serving documents? During a fault it answers with a gov.uk page instead.

    uv run python scripts/side_by_side/probe.py BENCH_DIR NUMBER [WAIT_MINUTES]

BENCH_DIR is claude-config/research/pdf-accounts/bench. Tries the newest accounts of one
company; with WAIT_MINUTES, tries again every three minutes until it works or time is up.
"""

import sys
import time
from pathlib import Path

import httpx

sys.dont_write_bytecode = True  # don't write into the research folder


def main() -> None:
    sys.path.insert(0, str(Path(sys.argv[1])))
    from fetch import BASE, UA, accounts_rows

    stop = time.time() + 60 * float(sys.argv[3] if len(sys.argv) > 3 else 0)
    with httpx.Client(headers=UA, timeout=60, follow_redirects=True) as client:
        while True:
            row = next((r for r in accounts_rows(client, sys.argv[2], 3) if r["pdf"]), None)
            if row is None:
                print("no accounts listed")
            else:
                r = client.get(BASE + row["pdf"])
                print(time.strftime("%H:%M:%S"), r.status_code, r.headers.get("content-type"), len(r.content),
                      [str(h.status_code) + " " + h.url.host for h in r.history], r.url.host, flush=True)
                if r.content.startswith(b"%PDF"):
                    sys.exit(0)
            if time.time() > stop:
                sys.exit(1)
            time.sleep(180)


if __name__ == "__main__":
    main()
