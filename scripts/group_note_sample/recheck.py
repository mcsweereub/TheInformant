"""Where the passages changed, and whether the code's checks dropped anything the model said.

    uv run python scripts/group_note_sample/recheck.py DOCS_DIR READ.json
"""

import json
import sys
from pathlib import Path

from informant.sources.group_note import group_note

sys.stdout.reconfigure(encoding="utf-8")
root, held = Path(sys.argv[1]), json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
for number, entry in held.items():
    note = group_note((root / entry["sample"] / number / "accounts.html").read_bytes())
    if note != entry["note"]:
        print(number, "passage", len(entry["note"] or ""), "->", len(note or ""))
    for key, said in (entry["reply"] or {}).items():
        got = entry.get(key) or {}
        for field, value in said.items():
            if value and value != got.get(field):
                print(number, "dropped or changed", key, field, repr(value), "->", got.get(field))
