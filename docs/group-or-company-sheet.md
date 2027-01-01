# The group's balance sheet or the parent company's? (jobs #398 and #429, 30 December 2026)

## The fault

Group accounts print two balance sheets: the group's, beside its income and cash flow statements,
and the parent company's, usually after the group's notes. The arithmetic, the second OCR engine
and the next year's accounts all agree with the wrong one, so nothing flagged it. DFS Furniture plc
(07236769) showed the parent's net assets, marked as checked, for five years:

| Accounts to | Shown before (the parent's) | Shown now (the group's) |
|---|---|---|
| June 2020 | 491.2m | 201.9m |
| June 2021 | 493.8m | 284.5m |
| June 2022 | 437.7m | 268.9m |
| June 2023 | 466.2m | 237.1m |
| June 2024 | 459.9m | 229.0m |

**Why DFS's own page lost.** Its accounts are sideways pages of small print. The quick first look at
every page shrank all pages to one width, so a sideways page's print came out about 30% smaller than
an upright one's. In 2021 only 9 figures could be read, below the 12 a statement needs, so the page
wasn't found. In 2022 and 2023 "Total equity" was read as "Totalequity" (or similar), so the page
seemed to have no equity total and lost to the parent's. In 2024 the income statement was missed too.

## The rules (`scan_group.py`, `scan_ocr.py`)

For every filing:

- A sideways page is shrunk by its shape, so its print stays as large as an upright page's.
- Spaces are optional in "total equity", "net assets" and the balance sheet rows.
- With a group and a company column for each year, the years may be on two lines. If the group's column
  isn't clearly the left one of each year, the figures are never shown as checked.
- Plural headings count: "Consolidated and Company Statements of Financial Position".

For group accounts only: those Companies House lists as such, or with "consolidated" or "group" in a
statement's heading.

- A page headed "Company balance sheet" (or parent, charity...), or a plain-headed one that mentions
  the section 408 exemption or the company's own profit, comes last and is never shown as checked.
- A balance sheet within 6 pages of the income or cash flow statement beats one further off. One
  further off is never shown as checked, nor is a plain-headed one with no other statement to place it
  by. A "detailed profit and loss account" at the back doesn't count as a statement here.
- A page whose heading the OCR lost is accepted within 6 pages of those statements if it has at
  least 5 of the 8 kinds of balance sheet row.
- A charity's sheet ending "Funds of the Charity" is its own; "Funds of the Group" is the group's.
- "Foo Group Limited" in a heading is only a name. "Consolidated and Society balance sheets" is the
  group's page.
- Not listed as a group, and its own statements come well before the first consolidated ones: the
  parent's accounts are attached. The parent's pages come last and are never shown as checked.

## Results

"Before" is main as it was at the start of #429 (scan version 10). Every changed figure was compared with
the page by eye.

| Set | Were the rules fitted to it? | Figures before and after | Changed |
|---|---|---|---|
| DFS, 9 filings | yes | 52, 56 | 9: five net assets (above), four missing 2024 figures now shown. All 9 match the pages |
| The 70 sampled companies, 140 filings | earlier rules were; two of these rules too (see below) | 921, 921 | none |
| 30 group companies not used before (seed 398), 60 filings | partly (see below) | 391, 403 | 17, in 5 companies. All match the pages |
| 10 more group companies, 20 filings, read after the rules above were set | no at first, then yes (see below) | 125, 125 | 16 in the final code, in 2 companies. The 12 shown now match the pages; 4 are no longer shown |

**Sample.** Against the hand-read answers: wrong and shown as checked 0 of 873, wrong and flagged 5 of
48, and 9 more flagged with the right digits in the wrong currency, the same before and after. This also
covers the sign and wrapped-label rules of versions 8 to 10, compared on only 16 of these companies
until now. Don't quote the 0 for an unseen company: earlier rules were fitted to this sample.
Two rules came from it: attached parent accounts (00876412) and detailed accounts (06861426). The first draft
would have marked those two companies' correct figures unverified.

**The 30 companies.** The page used was the group's in 58 of 60 filings (looked at by eye). In the other
two, 12348752's January 2025 accounts are the company's own, not a group's, and 13453712's 2026
statements weren't found. What changed:

- 12499437: cash for 2024 and 2025 was the parent's, shown as checked. Now the group's.
- 04196004 and 07514939: net assets and cash for three years each, missing before.
- 14291666: cash for two years was wrong and flagged. Now the right digits, still flagged.
- 10519700: one correct cash figure is now marked as checked.

Two rules were changed after seeing these companies: "Consolidated and Society" (01666751) and plural
headings (04196004, 07514939). Leave those three out for an unfitted result.

**The 10 more companies: the only test on companies no rule had seen, and it found faults.** At first,
4 newly shown figures were wrong and marked as checked, all in 05976748: its Group and Company columns
were found but read as this year and last year. In 04178503 the charity's own sheet was still
used for 2025 and 2026, because a line in the margin says "Consolidated". Both are fixed and now match the pages.
04178503's turnover and operating profit are no longer shown, as it is a charity (see
charity-accounts.md); they came from a note on page 55.

So there is **no unfitted result for the final rules**. Two of these 10 companies had wrong checked figures
before they were fixed, so expect some in companies not tried yet. Ten more are downloaded in the job's
`bench-data/fresh50.json` but were not read: the job ran out of budget.

**Net assets read more than 6 pages from the income statement:** three filings of two sampled
companies (00876412, 06861426). All three match the page. The distance is because a note or a detailed
account was read as the profit and loss page.

## Unfitted test (job #459, 31 December 2026, scan version 14)

Group companies no rule or person had looked at: drawn with `draw_groups.py` seed 459, leaving out anything
in the first 150 of the seed 398 draw, and keeping those whose two newest accounts are both PDF scans. The
code was frozen first (commit 57adfc8, run from a copy with `run.py --code`). Every net assets and cash figure
shown was compared with the balance sheet page by eye.

| | Right | Wrong, marked unverified | Wrong, marked as checked |
|---|---|---|---|
| Net assets | 26 | 0 | 0 |
| Cash | 25 | 0 | 0 |

**Error rate: 0 of 51 figures, in 0 of 9 companies (18 filings).** The group's sheet was used in all 18. One
printed figure wasn't shown: NI066157's cash for 2025, where only the current year has two number columns.

**This is under half the 20 companies planned, so it says little.** Companies House stopped serving documents
after these 9 (every download was redirected to a gov.uk page). Figures from one company aren't independent,
and 0 companies in 9 is still consistent with up to about 1 company in 4 having a wrong figure (95%). No rule
was changed, so the next companies from the same draw are just as unbiased and can be added to this table.

Companies: 09581720, 00404790, 08182786, 04594353, NI066157, 15735478, 00420452, 13578855, 11134019.

To add more, from a copy of the code at that commit in `bench-data/before/` (the draw of 250 starts with the
same companies as any shorter draw, while the snapshot is the same, `2026-12-30`):

```
python scripts/side_by_side/draw_groups.py SAMPLE bench-data 250 459
python scripts/side_by_side/fresh.py SAMPLE bench-data 30 bench-data/groups/candidates.json
python scripts/side_by_side/run.py bench-data/fresh.json bench-data bench-data/unseen.json --code bench-data/before
```

`fresh.py` records a company whose download failed as skipped. Remove those entries from
`bench-data/fresh.json` before running it again.

## The two limits, on real pages

- **NEAR = 6 stays.** In 118 of 119 filings the sheet was 1 to 5 pages from the nearest income or cash flow statement. The other
  (11 pages, 06861426) was measured to a detailed account at the back. Any limit from 5 to 8 makes the same first choice in every filing.
- **5 of 8 rows stays.** Of 121 chosen sheets, 102 had 5 to 7 rows. The rest had fewer, some because
  the sheet is split over two pages; they were found by their headings. Of 575 other pages nearby, two segment
  notes had 4 rows, and the three with 5 or more were all a parent's own balance sheet. A limit of 3 was tried
  and dropped, as those notes would pass.

## Faults seen that this job didn't fix

All were there before. The first three are wrong figures shown as checked. The first four were fixed in
job #454 (see [wrong-scale.md](wrong-scale.md)).

- 12348752, January 2025 accounts: whole pounds read as millions (net assets of 1.9 trillion for 2024).
- 13453712, 2025 accounts: the scan lost its decimal points, so 56.7m shows as 567m.
- 00102498 (BP): "$ million" missed, so net assets show as 74,000; turnover is read from page 201, not the
  group's income statement.
- 14291666: "USD'000" isn't recognised, so dollars are labelled as pounds (flagged).
- DFS 2021 to 2024: profit after tax was the line for continuing operations. Fixed since (below).

## The whole year's profit where part of the business was discontinued (job #453, scan version 14)

Where the word "discontinued" comes between a profit line and a later "profit for the year" line, the later
one is read, and "profit before tax + tax" adds the discontinued rows. Rows from the earnings per share or
comprehensive income headings down aren't considered. A "continuing operations" figure with a discontinued
result under it, but no whole-year line read, is not marked as checked.

| Accounts to (DFS) | Shown before | Shown now |
|---|---|---|
| June 2021 (as restated in 2022) | 92.1m | 88.7m |
| June 2022 | 44.2m | 31.4m |
| June 2023 | 23.0m | 26.2m |
| June 2024 | -4.7m | -4.4m |

No other DFS figure changed (56 before and after), and the last three rows match the pages by eye. The 70
sampled companies: 921 figures before and after, none changed. So the sample shows the rule does no harm
there; DFS is the only real filing it has been seen to fix.

## Running it

`SAMPLE` is `claude-config/research/pdf-accounts/sample`, `BENCH` the `bench` folder beside it. Copy the
old `src/informant` into `bench-data/before/` first.

```
python scripts/side_by_side/probe.py BENCH 07236769          # are documents being served?
python BENCH/fetch.py bench-data/sample 07236769 24          # DFS
python scripts/side_by_side/listed.py bench-data bench-data/dfs.json 07236769
python scripts/side_by_side/fetch.py SAMPLE bench-data/sample
python scripts/side_by_side/draw_groups.py SAMPLE bench-data 90
python scripts/side_by_side/fresh.py SAMPLE bench-data 30 bench-data/groups/candidates.json
python scripts/side_by_side/run.py LIST bench-data OUT.json [--code bench-data/before] [--part 1/3 --workers 6]
python scripts/side_by_side/diff.py BEFORE.json AFTER.json
python scripts/side_by_side/sheets.py bench-data AFTER.json --far 6
python scripts/side_by_side/why.py bench-data 07236769/2022-06-26        # why was a page chosen?
python scripts/side_by_side/choices.py bench-data --near 8 --diff        # try another limit, in seconds
python scripts/side_by_side/row_test.py bench-data
```

Run each with `uv run --extra scan`. `sheets.py --montage` draws the pages to check by eye. Download
in one stream: two at once and Companies House starts refusing pages. The first reading of
these companies takes about two hours with three processes; after that it comes from the cache.
