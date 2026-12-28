"""Score runs of run.py against the hand-read answer key, for chosen companies.

    uv run python scripts/side_by_side/score.py SAMPLE_DIR RESULTS.json [...]
        [--truth MORE.json] [--only N,N] [--except N,N]

Uses the research folder's score.py for the judging. --truth adds answer files of the same
shape (for filings read by eye after the sample was made). Every wrong figure is listed.
"""

import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True  # don't write into the research folder


def option(args: list[str], name: str) -> list[str]:
    values = []
    while name in args:
        i = args.index(name)
        values.append(args[i + 1])
        del args[i:i + 2]
    return values


def main() -> None:
    args = sys.argv[1:]
    more, only, excluded = option(args, "--truth"), option(args, "--only"), option(args, "--except")
    only = {n for v in only for n in v.split(",")}
    excluded = {n for v in excluded for n in v.split(",")}
    sys.path.insert(0, args[0])
    import score

    truth = score.load_truth()
    for path in more:
        truth.update(json.loads(Path(path).read_text(encoding="utf-8")))
    for path in args[1:]:
        results = json.loads(Path(path).read_text(encoding="utf-8"))
        results = {k: v for k, v in results.items() if (not only or k in only) and k not in excluded}
        figs = score.figures(results)
        verdicts = {k: score.judge(truth, k, f) for k, f in figs.items()}
        print(f"\n== {Path(path).stem}: {len(results)} companies, {len(figs)} figures")
        for label, verified in (("verified", True), ("flagged", False)):
            keys = [k for k, f in figs.items() if f["verified"] is verified]
            read = [k for k in keys if verdicts[k] != "unread"]
            wrong = sum(verdicts[k] == "wrong" for k in read)
            money = sum(verdicts[k] == "wrong-currency" for k in read)
            print(f"  {label:9} wrong value {score.interval(wrong, len(read))}; wrong currency {money}; "
                  f"unread {len(keys) - len(read)}")
        missing = total = 0
        for number, company in results.items():
            for end, where in score.sources(company, number).items():
                for field in score.FIELDS:
                    values, complete = score.printed(truth, where, field)
                    if complete and values:
                        total += 1
                        missing += (number, end, field) not in figs
        print(f"  printed figures not shown at all: {missing}/{total}")
        for k, f in sorted(figs.items()):
            if verdicts[k] != "right":
                values, _ = score.printed(truth, f["where"], k[2])
                print(f"    {verdicts[k]:14} {'VERIFIED' if f['verified'] else 'flagged '} "
                      f"{'/'.join(k)} got {f['value']:,.0f} printed {[round(v) for v, _ in values]}")


if __name__ == "__main__":
    main()
