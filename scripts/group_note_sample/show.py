"""Show the passages and the model's raw reply for some companies.

    uv run python scripts/group_note_sample/show.py READ.json NUMBER...
"""

import json
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
held = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
for number in sys.argv[2:]:
    entry = held[number]
    print(f"\n##### {number}\n{entry['note']}\n>>> reply: "
          f"{json.dumps(entry['reply'], ensure_ascii=False)}")
