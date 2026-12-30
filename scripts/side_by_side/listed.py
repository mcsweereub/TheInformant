"""Make a list file for run.py from companies downloaded with the research bench's fetch.py.

    uv run python scripts/side_by_side/listed.py DATA_DIR OUT.json NUMBER [NUMBER ...]

Newest filing for each year end, as The Informant takes them. No SIC codes, so the companies are
read as ordinary ones (not banks or insurers).
"""

import json
import sys
from pathlib import Path


def main() -> None:
    data, out = Path(sys.argv[1]), Path(sys.argv[2])
    accepted = []
    for number in sys.argv[3:]:
        newest: dict[str, dict] = {}
        for row in json.loads((data / "sample" / number / "index.json").read_text(encoding="utf-8")):
            if row["made_up"] and "Interim" not in row["description"] and (data / "sample" / number / f"{row['made_up']}.pdf").exists():
                newest.setdefault(row["made_up"], row)
        accepted.append({"number": number, "sic": [], "filings": [
            {"made_up": d, "filed": newest[d]["filed"], "description": newest[d]["description"]}
            for d in sorted(newest, reverse=True)]})
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"accepted": accepted}, indent=1), encoding="utf-8")
    print(out, [len(c["filings"]) for c in accepted])


if __name__ == "__main__":
    main()
