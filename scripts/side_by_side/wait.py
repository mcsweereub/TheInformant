"""Wait until a run of run.py has N companies: python wait.py OUT.json N [SECONDS]"""

import json
import sys
import time
from pathlib import Path


def count(path: Path) -> int:
    try:
        return len(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):  # not there yet, or half written
        return 0


def main() -> None:
    path, wanted = Path(sys.argv[1]), int(sys.argv[2])
    stop = time.time() + float(sys.argv[3] if len(sys.argv) > 3 else 580)
    while count(path) < wanted and time.time() < stop:
        time.sleep(10)
    print(count(path), "of", wanted)


if __name__ == "__main__":
    main()
