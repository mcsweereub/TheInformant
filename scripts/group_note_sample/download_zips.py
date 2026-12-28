"""Download some of the public daily accounts files and show how big the filings in them are.

    uv run python scripts/group_note_sample/download_zips.py OUT_DIR 2026-12-22 2026-12-23 ...
"""

import sys
import time
import zipfile
from pathlib import Path

import httpx

BASE = "https://download.companieshouse.gov.uk"


def main() -> None:
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    for day in sys.argv[2:]:
        name = f"Accounts_Bulk_Data-{day}.zip"
        target = out / name
        if not target.exists():
            with httpx.stream("GET", f"{BASE}/{name}", timeout=300, follow_redirects=True,
                              headers={"User-Agent": "personal-research-bench/0.1"}) as r:
                r.raise_for_status()
                with open(target, "wb") as f:
                    for chunk in r.iter_bytes():
                        f.write(chunk)
            time.sleep(1)
        with zipfile.ZipFile(target) as z:
            infos = z.infolist()
        sizes = [i.file_size for i in infos]
        print(name, target.stat().st_size // 1_000_000, "MB;", len(infos), "filings;",
              {f">={k}k": sum(s >= k * 1000 for s in sizes) for k in (50, 100, 200, 400)},
              infos[0].filename)


if __name__ == "__main__":
    main()
