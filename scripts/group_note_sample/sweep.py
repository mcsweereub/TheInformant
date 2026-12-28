"""Every sentence about consolidated or group accounts in filings where the pattern finds nothing.

    uv run python scripts/group_note_sample/sweep.py DOCS_DIR
"""

import json
import re
import sys
from pathlib import Path

from informant.sources.group_note import _readable_text, group_note

ABOUT = re.compile(r"consolidat|group (accounts|financial statements)", re.I)

sys.stdout.reconfigure(encoding="utf-8")
root = Path(sys.argv[1])
for sample, s in json.loads((root / "sample.json").read_text())["samples"].items():
    for i, p in enumerate(s["picked"]):
        document = (root / sample / p["number"] / "accounts.html").read_bytes()
        if group_note(document):
            continue
        text = _readable_text(document.decode("utf-8", errors="replace")).replace("\n", " ")
        found = {m.strip()[:300] for m in re.split(r"(?<=\.)\s+(?=[A-Z])", text) if ABOUT.search(m)}
        if found:
            print(f"\n##### {sample} {i} {p['number']}: {len(found)}")
            for sentence in sorted(found)[:12]:
                print(" *", sentence)
