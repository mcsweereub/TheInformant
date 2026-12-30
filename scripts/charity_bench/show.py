"""Print the pages chosen and each engine's charity readings from run.py's cache.

    uv run python scripts/charity_bench/show.py bench-data/03690871
"""

from __future__ import annotations

import json
import sys
from pathlib import Path


def main() -> None:
    data = json.loads((Path(sys.argv[1]) / "readings.json").read_text())
    for key, value in sorted(data.items()):
        pages = {k: [r + 1 if isinstance(r, int) else [r[0] + 1, *r[1:]] for r in v]
                 for k, v in value["pages"].items()}
        print(key, pages)
        for engine, result in value["engines"].items():
            for name, r in result["readings"].items():
                if name.startswith("charity"):
                    print(f"   {engine:6} {name:25} {r['value']} raw={r['raw']!r} p{r['page']} "
                          f"ok={r['checks']} bad={r['failed']} unsure={r['unsure']}")


if __name__ == "__main__":
    main()
