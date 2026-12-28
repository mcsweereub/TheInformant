"""Run the group-parent reader over the sampled filings and save what it says.

    uv run python scripts/group_note_sample/read.py DOCS_DIR OUT.json

Uses the configured model (by default your Claude plan through Claude Code); no key is read.
Answers already in OUT.json are kept for filings whose passages haven't changed, and the model's
raw reply is saved too, so a change to the checks can be replayed without asking again.
"""

import json
import sys
from pathlib import Path

from bs4 import BeautifulSoup

from informant.llm.accounts import ParentsExtraction, extract_group_parents
from informant.llm.backends.base import Completion
from informant.llm.extract import make_complete
from informant.sources.group_note import group_note


def main() -> None:
    root, target = Path(sys.argv[1]), Path(sys.argv[2])
    samples = json.loads((root / "sample.json").read_text())["samples"]
    held = json.loads(target.read_text(encoding="utf-8")) if target.exists() else {}
    complete, backend = make_complete()
    for sample, s in samples.items():
        for p in s["picked"]:
            number = p["number"]
            note = group_note((root / sample / number / "accounts.html").read_bytes())
            entry = held.get(number)
            if entry is None or entry["note"] != note or (note and entry["reply"] is None):
                entry = {"sample": sample, "note": note, "reply": None}
            if note:
                raw = []

                def ask(system, user, schema, entry=entry, raw=raw):
                    if entry["reply"] is not None:
                        return Completion(ParentsExtraction.model_validate(entry["reply"]), "saved")
                    c = complete(system, user, schema)
                    raw.append(c)
                    return c

                # The company's name isn't in the sample list, but the filing tags it.
                soup = BeautifulSoup((root / sample / number / "accounts.html").read_bytes(),
                                     "html.parser")
                tag = soup.find(attrs={"name": lambda n: n and n.endswith(
                    ":EntityCurrentLegalOrRegisteredName")})
                name = " ".join(tag.get_text().split()) if tag else number
                result = extract_group_parents(name, note, ask)
                if raw and raw[0].data is not None:
                    entry["reply"] = raw[0].data.model_dump()
                for key in ("smallest_group_parent", "largest_group_parent"):
                    value = getattr(result, key)
                    entry[key] = value.model_dump() if value else None
                entry["notes"] = result.notes
            held[number] = entry
            target.write_text(json.dumps(held, indent=1), encoding="utf-8")
            print(sample, number, "no passage" if not note else
                  json.dumps([entry["smallest_group_parent"], entry["largest_group_parent"]],
                             ensure_ascii=False), entry.get("notes") or "", flush=True)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
