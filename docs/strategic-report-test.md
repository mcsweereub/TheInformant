# The "front part" rule, tried on real scanned accounts

Tested 28 December 2026. Code: `narrative_pages` in `src/informant/sources/accounts_pdf.py` (used by the
lookup since; see the last section). Script: `scripts/narrative_test.py`.

## Verdict

**The front-part rule works for ordinary large private companies. It is weaker for long glossy listed
reports.**

- First set, 14 filings: the whole strategic report was included in all 14.
- But I changed the rules while looking at those 14, so that score flatters them. Five filings the rules had
  never seen gave a fairer one: **4 of 5 included the strategic report** on the first run. J D Wetherspoon's
  was missed completely. It is fixed now, and the fix has only been checked on the same filing.
- Prose OCR at full resolution is very good. **Money figures are occasionally misread** (`£113m` read as
  `EN13m`), so a later quote check must not rely on every digit.
- Almost every filing gives some reason for its turnover and profit changes. Some are thin.

## Results: first set (14 filings, used to develop the rule)

"Pages" are PDF page numbers. "Sent" counts the narrative pages plus the note pages. "Seconds" is wall-clock
on a 20-thread PC: the quick pass over every page (which the lookup already does) plus the full-resolution
pass over the sent pages.

| Company | All pages | Strategic report | Whole report in? | Sent | Note page | Seconds (quick + full) | Prose OCR | Reason for turnover change? | Reason for profit change? |
|---|---|---|---|---|---|---|---|---|---|
| Warburtons | 49 | 4-12 | Yes | 20 | 35 | 15.6 + 8.8 | Clean | Yes: volumes | Yes: turnover, margins |
| Tesco Stores | 65 | 4-10 | Yes | 18 | 36-37 | 22.3 + 8.6 | Clean | Yes: volume, price, 53rd week | Yes: sales, savings, offset by costs |
| Bettys & Taylors | 31 | 4-8 | Yes | 12 | 24 | 9.9 + 8.1 | Clean | Yes: prices, products, footfall | Yes: raw materials, wage costs |
| Timpson | 41 | 4-10 | Yes | 18 | 27 | 11.7 + 6.7 | Fair: lower-resolution scan, `i` often read as `1` | Partly: key and watch sales | No: margin fell, not explained |
| Iceland Foods | 55 | 4-15 | Yes | 27 | 41 | 16.0 + 10.8 | Good: odd slip | Yes: pricing, volume, 53-week comparison | Yes: investment, interest |
| Brompton Bicycle | 48 | 4-11 | Yes | 14 | 30 | 12.4 + 7.4 | Good: odd digit spacing | Yes: fewer units, richer mix | Yes: overheads; margin: duty, airfreight |
| Richer Sounds | 32 | 3-7 | Yes | 12 | 23 | 9.9 + 8.3 | Clean | Yes: stock, range, market share | Partly: general remarks only |
| Aldi Stores | 74 | 4-32 | Yes | 41 | 54 | 24.7 + 18.1 | Good: poor in dense climate tables | Yes: demand, expansion (brief) | Yes: price investment, costs |
| Lidl GB | 49 | 3-17 | Yes | 27 | none exists | 16.0 + 12.3 | Good despite a speckled scan | Yes: customers, demand | Yes: same sentence |
| bet365 | 63 | 4-14 | Yes | 21 | 41 | 18.7 + 7.7 | Good: odd slip | Yes: sports and gaming growth | Yes: costs, restructuring |
| Ella's Kitchen | 33 | 4-9 | Yes | 15 | 24 | 12.0 + 7.9 | Good: odd slip | Yes: customer transition, TV broadcast | Yes: inflation (margin) |
| Dishoom | 40 | 4-7 | Yes | 13 | 27-28 | 10.3 + 6.2 | Clean | Yes: like-for-like, new sites | Partly: EBITDA and exceptional costs, not profit before tax |
| Octopus Energy | 49 | 3-13 | Yes | 21 | 35 | 15.3 + 8.8 | Good: stray quote marks | Partly: headwinds listed, driver not stated | Partly: general remarks |
| Arnold Clark | 101 | 7-32 | Yes | 39 | 61 | 27.6 + 15.2 | Good, but **figures misread**: `£113m`, `£5.2bn`, `£651m` | Yes: new and used car sales, prices | Yes: margins, employment costs |

Note pages were all checked against the page sheets or the page text. Lidl states in its accounting policies
that all turnover is in Great Britain, and has no separate turnover note.

**How OCR quality was judged.** By eye. For Arnold Clark (two pages), Timpson, Lidl, Brompton and bet365 I
compared the text with the page image. For the rest I read the extracted explanation text without the image,
so a plausible but wrong digit could have slipped past. No character accuracy was measured.

## Results: five unseen filings

| Company | All pages | Strategic report | First run | After fixes | Sent | Seconds (quick + full) | Reason for turnover / profit? |
|---|---|---|---|---|---|---|---|
| Screwfix | 43 | 4-10 | Report and note in | Same | 14 | 13.9 + 8.8 | Yes / yes |
| Pret A Manger (Europe) | 57 | 3-6 | Report and note in | Same | 14 | 18.0 + 7.4 | Yes / yes |
| John Lewis plc | 154 | 4-15 | Report in; **no note** | Report and note pages 34-35 | 14 | 40.3 + 7.3 | Yes / yes |
| Greggs plc | 182 | about 2-71 | Report and note in, but **122 pages kept** | Same | 123 | 44.4 + 41.7 | Yes / yes |
| J D Wetherspoon | 94 | 57-63 | **Strategic report missed**; no note | Report and note page 26 | 8 | 33.0 + 7.8 | Partly / yes, but **in the chairman's statement, which is now not sent** |

## Failures and what was done

Fixed, each with a unit test on invented text:

| Failure | Seen in | Cause |
|---|---|---|
| Auditor's report not found | first set | its opinion names every statement, so it looked like a contents page; or "to the" wrapped |
| Long report cut wrongly | first set, Iceland | "Governance" subheading; "approved by and signed on behalf of"; "Report of the directors" |
| Note missed | first set, Tesco | OCR read "4." as "4," |
| Contents page taken as the report's start | Wetherspoon | contents title not recognised in a two-column page |
| Notes not searched | John Lewis, Wetherspoon | auditor's report comes after the notes |
| Numbered headings missed | John Lewis | "2.1 Segmental reporting", and a table under a second heading |
| Accounting policy taken as the note | Octopus | section numbers such as "2.6" counted as amounts |

Still open:

1. **The long-report cut can drop the explanation.** Wetherspoon's strategic report says the business review
   is in the chairman's statement, at pages 3-10. The rule keeps pages 57-63 only. For long reports, also
   keep the chairman's or chief executive's statement and the financial review. This is the most important
   gap.
2. **Greggs has no page headed "Strategic report"** (it is a navigation tab), so 122 pages are kept. A
   sentence on page 71, "The Strategic Report was approved by the Board", would be a safe place to stop.
3. **The long-report cut is barely tested.** It fired on only two real filings (John Lewis, Wetherspoon). On
   the first set, where nothing was over 40 pages, forcing the cut gave the right pages for 13 of 14; Arnold
   Clark (no heading) would have been kept whole.
4. **Aldi sits exactly at the 40-page limit**, mostly climate disclosure. Many large companies will be near
   it, so the limit decides a lot of cost.

## What this means for the next step

- Sending the front part is affordable for private companies: 12 to 41 pages in the first set.
- The extra time over today's lookup is the full-resolution pass: about 6 to 18 seconds here, 42 for Greggs.
- A quote check should allow small OCR differences. A rule that "every number in the reason appears in the
  quote" still holds, but the number itself may be misread, so compare money figures with the accounts'
  figures before showing them.

## Re-running

The filings are not in git. Download each with claude-config's `research/pdf-accounts/bench/fetch.py`
(`fetch.py bench-data <company number> 1`), then:

    uv run python -I scripts/narrative_test.py bench-data bench-data/_out --sheets

First set: 00178711, 00519500, 00543821, 00675216, 01107406, 01261512, 01402643, 02321869, 02816429,
04241161, 05183743, 06226963, 09263424, SC036386. Unseen set: 00233462, 00502851, 01709784, 01854213,
03006378.

## Used by the lookup: first real run (28 December 2026)

`sources/reasons.py` now sends these pages to Claude, one call per PDF filing. Two gaps above are
partly closed: long reports also keep the chairman's or chief executive's statement and the
financial review, and a long report with no page headed "Strategic report" stops where it says the
report was approved. Neither change has been re-run on the filings above.

Run with `scripts/reasons_try.py` on two scanned filings each of two companies (model
`claude-opus-5-6`):

| Company | Pages sent | Records kept | Time, both filings |
|---|---|---|---|
| Premier Farnell (00876412), holding company | 11 and 11 | none: it reports the loss and profit and never says why | 76 s |
| Transforming Lives for Good (03690871), charity | 23 and 21 | 3 for 2025, 5 for 2024 | 86 s |

Found on the way, both fixed with tests: an auditor's report addressed "to the Trustees" was not
recognised, and OCR lost the heading on the auditor's first page. Both had sent the whole document.

Still open:

- **Two-column pages** can be read across the columns, so a true quote fails the check. One record
  was lost this way on one run (the charity's chair's statement).
- Some records explain a budget or a financial position, not a change in a figure.
