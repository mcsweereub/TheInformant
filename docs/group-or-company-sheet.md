# The group's balance sheet or the parent company's? (job #398, 30 December 2026)

**Status: the rule is written and unit-tested on invented text only. It has not been run on any real
filing.** Companies House redirected every accounts download to a gov.uk page while this was built.

## The fault

Group accounts print two balance sheets: the group's, beside its income and cash flow statements,
and the parent company's, usually after the group's notes. For DFS Furniture plc (07236769) the
accounts to June 2021, 2022 and 2023 were read from what looks like the parent's sheet and shown as checked.

The old choice of page ranked by: not a restatement note, has a net assets line, "consolidated" or
"group" in the heading, then **the most figures**. It never looked at where the page was, nor at
"Company" in a whole page's heading. The arithmetic, the second OCR engine and the next year's
accounts all agree with the wrong page, so nothing flagged it.

Not known yet: why DFS's own consolidated page lost (2022) or wasn't found (2021). That needs the pages.

## The rule (`scan_group.py`, `scan_ocr.choose`)

Only for group accounts: those Companies House lists as such, or with a "consolidated" or "group"
statement heading. Other companies' pages are chosen as before.

- A page headed "Company balance sheet" (or parent, charity...), or a plain-headed one that mentions
  the section 408 exemption or the company's own profit, comes last and is never shown as checked.
- A balance sheet within 6 pages of the income or cash flow statement beats one further off. One
  further off is never shown as checked, nor is a plain-headed one with no other statement to place it by.
- A page whose heading the OCR lost is accepted within 6 pages of those statements if its rows are
  a balance sheet's (at least 5 of 8 kinds).
- "Foo Group Limited" in a heading is only a name.

The 6-page limit and the 5-of-8 test are judgement, not measured.

## Still to measure

| Set | Fitted? | Result |
|---|---|---|
| DFS, accounts to 2021, 2022, 2023 | yes | not run |
| The 70 sampled companies, before and after | earlier rules were fitted to them | not run |
| 30 group companies never used (`draw_groups.py`, seed 398) | no | not run |

## Running it

`SAMPLE` is `claude-config/research/pdf-accounts/sample`, `BENCH` the `bench` folder beside it. Save
the old reader first: `git show ed15b4a:src/informant/...` into `bench-data/before/informant`.

```
python scripts/side_by_side/probe.py BENCH 07236769          # is the service back?
python BENCH/fetch.py bench-data/sample 07236769 9           # DFS
python scripts/side_by_side/fetch.py SAMPLE bench-data/sample
python scripts/side_by_side/draw_groups.py SAMPLE bench-data 90
python scripts/side_by_side/fresh.py SAMPLE bench-data 30 bench-data/groups/candidates.json
python scripts/side_by_side/run.py LIST bench-data OUT.json [--code bench-data/before]
python scripts/side_by_side/diff.py BEFORE.json AFTER.json
python scripts/side_by_side/sheets.py bench-data AFTER.json --far 6
```

Run each with `uv run --extra scan`. `sheets.py --montage` draws the pages to check by eye.
