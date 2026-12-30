"""Draw random group-accounts companies that were never candidates for the research sample.

    uv run python scripts/side_by_side/draw_groups.py SAMPLE_DIR DATA_DIR WANTED [SEED]

Downloads Companies House's public company snapshot (about 500 MB, no key) to DATA_DIR/bulk and
writes DATA_DIR/groups/candidates.json, with empty sample.json and holdout.json beside it, so
fetch_groups.py can download from it.
"""

import csv
import io
import json
import random
import sys
import zipfile
from pathlib import Path

sys.dont_write_bytecode = True  # don't write into the research folder


def main() -> None:
    sample, data, wanted = Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3])
    seed = int(sys.argv[4]) if len(sys.argv) > 4 else 398
    sys.path.insert(0, str(sample))
    from draw import download

    used = {c["number"] for c in json.loads((sample / "candidates.json").read_text(encoding="utf-8"))["candidates"]}
    archive = download(data / "bulk")
    pool = []
    with zipfile.ZipFile(archive) as z, z.open(z.namelist()[0]) as raw:
        lines = io.TextIOWrapper(raw, encoding="utf-8", errors="replace")
        header = [h.strip() for h in next(csv.reader([next(lines)]))]
        col = {h: i for i, h in enumerate(header)}
        # Only lines mentioning GROUP are parsed: ten times quicker than parsing all 5.7 million.
        for row in csv.reader(line for line in lines if '"GROUP"' in line or ",GROUP," in line):
            if len(row) < len(header) or row[col["Accounts.AccountCategory"]].strip() != "GROUP" \
                    or row[col["CompanyStatus"]].strip() != "Active":
                continue
            number = row[col["CompanyNumber"]].strip()
            if number not in used:
                pool.append({"number": number, "name": row[col["CompanyName"]].strip(), "category": "GROUP",
                             "sic": [v.split(" - ")[0].strip() for i in (1, 2, 3, 4)
                                     if (v := row[col[f"SICCode.SicText_{i}"]]).strip()]})
    pool.sort(key=lambda c: c["number"])
    out = data / "groups"
    out.mkdir(parents=True, exist_ok=True)
    (out / "candidates.json").write_text(json.dumps(
        {"snapshot": archive.name, "seed": seed, "eligible": len(pool),
         "candidates": random.Random(seed).sample(pool, wanted)}, indent=1), encoding="utf-8")
    print(archive.name, len(pool), "group companies to draw from")


if __name__ == "__main__":
    main()
