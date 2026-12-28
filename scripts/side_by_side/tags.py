"""List the layout tags in the hand-read answer key: python tags.py TRUTH_DIR"""

import json
import sys
from pathlib import Path

tags: dict[str, set[str]] = {}
for f in sorted(Path(sys.argv[1]).glob("*.json")):
    for ref, entry in json.loads(f.read_text(encoding="utf-8")).items():
        for tag in entry["tags"]:
            tags.setdefault(tag, set()).add(ref)
for tag, refs in sorted(tags.items(), key=lambda t: len(t[1])):
    print(f"{tag}: {len(refs)} filings", " ".join(sorted(refs)) if len(refs) < 40 else "")
