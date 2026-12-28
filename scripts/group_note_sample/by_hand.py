"""Print, for reading by hand, every line of each sampled filing that could be about a parent.

    uv run python scripts/group_note_sample/by_hand.py DOCS_DIR SAMPLE [FIRST [COUNT]]

The net is deliberately far wider than the pattern being tested, so a note it misses still shows.
"""

import json
import re
import sys
from pathlib import Path

from informant.sources.group_note import _readable_text, group_note

WIDE = re.compile(
    r"controlling (party|entity)|smallest|largest|headed by|heads? the|holding company|"
    r"(ultimate|immediate) (parent|holding)|parent (company|undertaking|entity) (is|of|,)|"
    r"(subsidiary|member) (undertaking )?of|consolidated (in|into|within)\b|included (in|with)in the|"
    r"(consolidated|group) (financial statements|accounts) (of|are|can|may|for|which|prepared|drawn)|"
    r"(prepares?|publishes) (the )?(consolidated|group)", re.I)
# Audit report and policy boilerplate that mentions parents without naming one.
SKIP = re.compile(r"other information|adequate accounting records|owners of the parent|"
                  r"basis of accounting|in our opinion|we have audited|a subsidiary is an entity", re.I)


def main() -> None:
    root, sample = Path(sys.argv[1]), sys.argv[2]
    picked = json.loads((root / "sample.json").read_text())["samples"][sample]["picked"]
    first = int(sys.argv[3]) if len(sys.argv) > 3 else 0
    count = int(sys.argv[4]) if len(sys.argv) > 4 else len(picked)
    for i, p in enumerate(picked[first:first + count], first):
        document = (root / sample / p["number"] / "accounts.html").read_bytes()
        document = document.decode("utf-8", errors="replace")
        lines = _readable_text(document).split("\n")
        keep = sorted({j for k, line in enumerate(lines)
                       if WIDE.search(line) and not SKIP.search(line)
                       for j in range(k - 1, k + 2) if 0 <= j < len(lines)})
        note = group_note(document)
        print(f"\n##### {i} {p['number']} | owner: {p['psc_owner']} | pattern: "
              f"{len(note) if note else 'NONE'}")
        previous, used = -2, 0
        for j in keep:
            if used > 8000:
                print("  ...(cut)")
                break
            prefix = "" if j == previous + 1 else "-- "
            print(prefix + lines[j][:700])
            previous, used = j, used + len(lines[j][:700])


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
