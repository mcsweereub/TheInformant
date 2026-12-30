# Group and company figures side by side (job #349, 28 December 2026)

## Which filings have the layout

All 140 filings of the 70 sampled companies were searched, plus 60 filings of 30 further companies.

| Layout | Companies |
|---|---|
| Two sheets on one sideways page | 1: 03690871, a charity (both filings; statements on 12 pages) |
| Group and Company columns in one table | 3: 04718227, 09913581 (group only), FC013648 |

Only the first was being read wrongly. Its group and charity balance sheets swap sides between
years, and one page holds the charity's balance sheet beside the group's cash flow statement.
Four other companies have a page with a blank middle margin that is not two pages; they are left
whole.

## Rules

- A wide page with a blank middle margin, where each half has its own heading, is two pages
  (`scan_spread.py`). Each half is found and read on its own.
- In group accounts, a half headed company, charity, parent, society, association or trust is never
  read. Nor is a plain-headed half beside a group one holding the same statement.
- Both halves the same statement and neither heading saying whose: read, never verified.
- One table with a repeated pair of years: the pair under "Group" is read; if the headings don't
  settle it, the left pair, never verified.

## Results

Scored against the hand-read answers in `claude-config/research/pdf-accounts/sample/truth/`.

**Fitted set: the four companies above.** The rule was written while looking at them, so this shows
the fault is fixed, not how often the rule works.

| | Verified wrong | Flagged wrong |
|---|---|---|
| Before | 2 of 42 | 3 of 11 |
| After | 0 of 46 | 0 of 8 |

All of the change is in the charity.

**The other 66 sampled companies**, not looked at while writing this rule: 864 figures, every one
the same before and after. Verified wrong 0 of 824, flagged wrong 5 of 40, wrong currency 9 (all
flagged). Don't quote that 0: the reading rules before this job were fitted to these companies.

**30 companies outside the sample** (17 with group accounts), never used for any rule: 342 figures,
every one the same before and after. Their figures were not hand-checked, so this says only that
the new rules leave them alone.

## What this doesn't show

- The sideways-page rule has **one real example**. No unseen company had the layout (about 1 in 100
  here), so how it does on another filer's version is untested.
- A spread is only cut if it is wider than tall once upright, has a blank margin of at least 5% of
  the width, and each half has a heading. Otherwise it is read as one page, as before.
- A charity's statement of financial activities wasn't read at the time. It is now
  ([charity-accounts.md](charity-accounts.md)), but not yet tried on this charity's own pages.

## Running it again

The scripts are in `scripts/side_by_side/`; downloads and the OCR cache go in `bench-data/` (not in
git). `fetch.py` and `fresh.py` download from the public Companies House pages without a key,
`layouts.py` finds sideways pages, `run.py` reads, `score.py` and `diff.py` compare.
