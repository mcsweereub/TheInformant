## 7. Test on real Companies House scans (28 December 2026)

*To be appended to `claude-config/research/bank-insurer-accounts/FINDINGS.md`. It replaces "Still not tested
on scans" at the top of that file and section 5.*

**What was run.** The Informant's `sources/scan_backfill.backfill` (page finding, Tesseract psm 4 and 6,
RapidOCR where needed, table rules, checks, cross-year merge; no language model) on 15 filed PDFs, three per
company, downloaded from the public Companies House pages with `research/pdf-accounts/bench/fetch.py`. None
had a text layer or an iXBRL copy. The answer key was read by eye from the page images
(`scripts/bank_bench/key.json`). The pipeline's output was not looked at until the key for that company was
written. Each sector was set by hand from the company's kind, not looked up from its SIC code.

| Company | Basis (from the accounts) | Filings (year ends) |
|---|---|---|
| Monzo Bank Limited (09446231) | FRS 101, then IFRS | March 2024, 2025, 2026 (about 200 pages each) |
| Reliance Bank Limited (00068835) | FRS 102 | March 2024, 2025, 2026 |
| U K Insurance Limited (01179980) | IFRS 17 | December 2023, 2024, 2025 |
| Methodist Insurance PLC (00006369) | **IFRS 17, not FRS 103** as section 5 assumed | December 2023, 2024, 2025 |
| Cornish Mutual Assurance (00078768), added | FRS 102 + FRS 103, Schedule 3 account | September 2023, 2024, 2025 |

### 7.1 Results

68 figures: four years per company (each filing's year plus the oldest comparative). "Right" means equal to
the key and marked verified. For Monzo's top line, right means showing nothing, because no total income line is
printed ("Total Revenue" is gross).

| Company | Code | Top line | PBT | Total equity | Deposits | Wrong **and verified** |
|---|---|---|---|---|---|---|
| Monzo | before | 2 of 4 | 4 of 4 | 3 of 4 | 4 of 4 | 2 |
| | after | 4 of 4 | 4 of 4 | 4 of 4 | 4 of 4 | 0 |
| Reliance | before | 0 of 4 | 4 of 4 | 0 of 4 | 0 of 4 | 8 |
| | after | 4 of 4 | 4 of 4 | 4 of 4 | 4 of 4 | 0 |
| U K Insurance | before | 4 of 4 | 3 of 4 | 4 of 4 | - | 0 |
| | after | 4 of 4 | 3 of 4 | 4 of 4 | - | 0 |
| Methodist | before | 3 of 4 | 3 of 4 | 0 of 4 | - | 4 |
| | after | 4 of 4 | 4 of 4 | 4 of 4 | - | 0 |
| Cornish Mutual | before | 4 of 4 | 0 of 4 | 0 of 4 | - | 0 |
| | after | 4 of 4 | 4 of 4 | 4 of 4 | - | 0 |
| **All 68** | before | | | | | **14** (38 right, 15 missing, 1 wrong but flagged) |
| | after | | | | | **0** (67 right, 1 wrong but flagged) |

**Read the "after" rows with care.** The fixes were made from these same documents, so "after" shows that the
faults are fixed, not how well unseen banks and insurers are read. The "before" rows are the honest measure.
Confidence: **High** for what happened on these 15 filings; **Low** for how far it generalises (two banks,
three insurers).

**Page finding** (the statement page was among the first two candidates, which are the ones read):

| | Profit and loss | Balance sheet |
|---|---|---|
| Before | 14 of 15 (missed Methodist 2025) | 14 of 15 (missed Monzo 2024) |
| After | 15 of 15 (13 first choice, 2 second) | 15 of 15 (all first choice) |

**Checks passed** (after, current-year figures, at least one engine):

- PBT + tax = profit for the year: 12 of 15 filings. Not U K Insurance 2025, nor Methodist 2024 and 2025 (their
  profit line, "attributable to equity holders", is not recognised).
- Some arithmetic check on profit before tax: 14 of 15 (all but U K Insurance 2025).
- Balance sheet identity: 1 filing only (Methodist 2023). The code compares "net assets" with "total equity"
  rows; it does **not** check total assets - total liabilities = total equity, so equity and deposits are
  mostly verified by the next year's filing or by two different OCR engines agreeing.

### 7.2 Failures found and fixed

Each has a test in `tests/test_bank_scan_faults.py`.

| # | Failure | Cause | Effect before |
|---|---|---|---|
| 1 | Balance sheet in whole pounds read as thousands: **1,000 times too big, verified** | A company number such as "00068835" counted as a "000" unit mark | 12 figures (Reliance, Methodist). **Not only banks and insurers:** any company with a number starting 000 and whole-pound accounts was exposed |
| 2 | Profit after bad debts shown as total income, verified | "Net operating income" was only rejected below a line saying "impairment"; Monzo says "Credit loss expense" | 2 figures |
| 3 | Small bank's top line not found | "Operating Income" not a recognised label | 4 figures (Reliance) |
| 4 | Statutory insurer's PBT not found | Technical and non-technical accounts are on two pages; only the first was read | 4 figures (Cornish Mutual) |
| 5 | Mutual's equity not found | Called "Members' funds" | 4 figures (Cornish Mutual) |
| 6 | Profit and loss page not found | Heading scanned as "Statement of.Profit or Loss" | 2 figures (Methodist 2025) |
| 7 | Balance sheet page not found | Large heading scanned as "Statement of financial posi" | 1 figure (Monzo, 2023 equity) |

The cached-reading version was raised to 3, so saved scan readings are redone.

### 7.3 Still failing or not covered

- **U K Insurance 2025 PBT: read £70.9m, printed £10.9m.** Both Tesseract passes misread "1" as "7"; RapidOCR
  read it correctly but its arithmetic check did not pass either. It is marked unverified.
- **A wrong unit still passes every check** if it is wrong for a whole page: all rows scale alike, and engines
  and later filings can repeat it. Only the specific cause in failure 1 is fixed.
- **Monzo has no top line at all.** Its statements print none that is not gross or after bad debts. The sum in
  section 3.1 is not implemented.
- Monzo's year to **28 February 2023** is labelled 31 March 2023: an oldest comparative's date is assumed to be
  a year before.
- Not tested: a Schedule 2 bank using the legal line names (Reliance uses its own), a life insurer, an insurer
  that shows "Earned premiums" as its only top line, the annual-report and language-model path, and whether
  these changes move any ordinary company's figures (only the unit tests were run for those).

### 7.4 What this changes in earlier sections

- 1.3 confirmed on the filing itself: Monzo's "Total Revenue" (£1,724m, 2026) includes interest received.
- 1.5 and 3.2: the two banks used "Customer deposits" (Monzo) and "Customer Accounts" (Reliance).
- 3.4: on these filings page finding failed only on damaged headings, not on insurer wording.
- Skill `uk-accounts-pdf-figures`: add "a company number is not a unit mark" and "join technical and
  non-technical account pages".

### 7.5 Repeating it

```
uv run python <claude-config>/research/pdf-accounts/bench/fetch.py bench-data/banks-insurers 09446231,00068835,01179980,00006369,00078768 3
uv run python scripts/bank_bench/run.py bench-data/banks-insurers bench-data/cache bench-data/results.json
uv run python scripts/bank_bench/score.py bench-data/cache bench-data/results.json
```

`fetch.py` takes the newest three filings, so later runs may get other years than the key covers. A full run
takes about 17 minutes. `bench-data/` is not committed.

## 8. Sums for the Companies Act formats (30 December 2026)

This replaces the statements above that the Schedule 2 sum is not implemented.

- **Total income** (`sources/scan_statutory.py`): for a profit and loss account that says "interest
  receivable", add interest, dividends, fees, dealing and other operating income, less interest and fees paid.
  Shown only if that total less every charge is the printed profit before tax, and every row is one the code
  knows. IFRS statements ("interest income", as Monzo's) are not summed.
- **Total equity**: where none is printed and total liabilities equals total assets, add the capital and reserve
  rows. Shown only if the rows between the two totals add up to total liabilities.
- Both are listed in the period's `calculated` list.

**Neither sum has been run on a real filing.** The tests use the legal line names with made-up figures; a drawn
page image was read with Tesseract once, which showed that the "£000" line under the years reads as a row of
noughts (now skipped). Real statements wrap long labels, and a row the code doesn't know means no figure.

### The 15 filings re-read, 30 December 2026

Re-read from an empty cache once Companies House served documents again (`scan_backfill.VERSION` 8). No verified
figure was wrong and none was missing. The one wrong figure is still U K Insurance's 2025 profit before tax, shown
unverified. No figure in these filings was calculated, so the two sums above are still untried on a real one.

Two faults were found and fixed:

- **Monzo's total equity for 2024 and 2023 had gone missing.** Since "total liabilities" was accepted on a balance
  sheet page, a five-year summary without an equity total beat the statement that prints one. A page with an equity
  total now comes first.
- **A dashed box round a column was read as a bracket** ("902,649)"), so Monzo's 2025 accounts read alone gave
  negative equity, unverified, although another engine's figure had passed its sums. Engines that differ only in
  sign no longer count as disagreeing on the unit.

The first column below is what was recorded on 28 December. The 30 December reading is the same.

| Company, year end | Figure | Read 28 December | Hand-read from the PDF |
|---|---|---|---|
| Monzo, March 2026 / 2025 / 2024 | total income | none shown | none printed |
| | profit before tax, £000 | 132,270 / 52,107 / 16,068 | same |
| | total equity, £000 | 1,028,777 / 902,649 / 598,908 | same |
| | customer deposits, £000 | 25,708,278 / 16,599,368 / 11,197,621 | same |
| U K Insurance, December 2025 / 2024 / 2023 | insurance revenue, £m | 4,106.5 / 4,561.4 / 3,599.6 | same |
| | profit before tax, £m | **70.9 (unverified)** / 169.2 / 130.5 | **10.9** / 169.2 / 130.5 |
| | total equity, £m | 2,036.1 / 1,729.1 / 1,601.9 | same |
| Cornish Mutual (Schedule 3), September 2025 / 2024 / 2023 | gross premiums written, £ | 36,344,276 / 33,434,435 / 29,489,951 | same |
| | profit before tax, £ | 4,910,280 / 3,563,890 / -1,071,020 | same |
| | total equity, £ | 34,267,740 / 29,357,460 / 25,783,571 | same |

## 9. Three more banks (30 December 2026, scan version 10)

C. Hoare & Co, Weatherbys Bank and Cambridge & Counties Bank, nine filings, read by eye first (`key.json`).
Four kinds of missed figure were found and fixed: wrapped labels, "Customers' accounts", an equity total
with no label, and a balance sheet heading sharing its line with the running header. The income sum no
longer counts "Total operating expenses" as one more expense. After the fixes the job reported 46 of 48
figures right and verified, 2 flagged and none wrong. The fixes were made from these banks' own pages, so
that isn't an estimate for an unseen bank.

Checked again after merging: all 82 figures from the first five companies' 15 filings, and all 208 from 16
ordinary companies in the research sample (32 filings), are the same as before the change.
