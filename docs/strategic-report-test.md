# The "front part" rule, tried on real scanned accounts

Tested 28 December 2026. Code: `narrative_pages` in `src/informant/sources/accounts_pdf.py` (used by the
lookup since; see the last section). Script: `scripts/narrative_test.py`.

## Verdict

**The front-part rule works for ordinary large private companies. On long glossy listed reports it now
keeps the explanation, but often keeps far more pages than needed** (see "Long listed reports" below,
which replaces the first round's findings on them).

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

Items 1 and 2 of what was then open (the chairman's statement dropped from long reports, and Greggs
kept whole) are dealt with in the next section.

## Long listed reports

Tested 28 December 2026, later the same day. For reports with more than 40 pages before the auditor's
report, the rule now:

1. keeps the strategic report, plus pages headed as the chairman's or chief executive's statement, letter or
   review, or the financial review, wherever they are (with untitled pages between them, and one after);
2. ends at "The Strategic Report was approved by the Board", with or without a heading;
3. if the "Strategic report" heading is only a navigation tab, keeps from page 1 and uses it to find the end;
4. with neither a heading nor that sentence, keeps everything.

### Six new filings used to develop the change, plus Greggs, Wetherspoon and John Lewis

"Old" and "New" count the front pages kept, without the turnover note. "Sent" adds the note pages.
"Seconds" is the quick pass over every page plus the full-resolution pass over the sent pages (20-thread PC).

| Company | All pages | Old | New: pages kept | Sent | Seconds (quick + full) | What the new pages hold |
|---|---|---|---|---|---|---|
| Greggs | 182 | 122 | 1-71 | 72 | 43 + 25 | chair 10-11, chief executive 16-21, financial review 59-63; ends at the approval on 71 |
| J D Wetherspoon | 94 | 7 | 3-11, 57-63 | 17 | 32 + 10 | **chairman's statement 3-10**, one appendix page, strategic report |
| John Lewis | 154 | 12 | 4-15 | 14 | 41 + 7 | unchanged |
| Marks and Spencer | 208 | **1** | 1-50 | 51 | 66 + 29 | chairman 4, chief executive 5, financial review 18-26, risks to 50 |
| Fuller, Smith & Turner | 172 | 107 | 1-54 | 56 | 48 + 24 | executive chairman 10-12, financial review 30-32; ends at the approval on 54 |
| Howden Joinery | 225 | 36 (cut mid-review) | 2-68 | 67 | 67 + 26 | chairman 21, chief executive from 24, financial review 33-38 |
| Halfords | 191 | 52 | 2-3, 10-61 | 55 | 65 + 25 | chair 10, chief executive 12-14, financial officer 28-31; ends at the approval on 61 |
| Pets at Home | 159 | 90 | 1-27 | 29 | 64 + 17 | chair 2, financial officer's review 17-20; ends at the approval on 27 |
| Card Factory | 186 | **6, all Directors' report** | 1-80, 82-83 | 82 | 51 + 30 | chair 10, chief executive from 20, financial officer 66-73; 82-83 are governance, kept in error |

### Four filings the change had never seen

The code was frozen and then run once on these.

| Company | All pages | First run | After two more fixes | Sent | Seconds (quick + full) |
|---|---|---|---|---|---|
| Persimmon | 200 | **Failed:** kept 38 pages, most of the strategic report missing, including the start of the financial review | 1-123 (strategic report is 1-82; the rest is governance) | 124 | 60 + 55 |
| Mitchells & Butlers | 196 | Explanation in; 77 pages (5-81) | 1-67; ends at the approval on 66 | 69 | 64 + 29 |
| Dunelm | 168 | Explanation in; 126 pages, not cut | Same | 126 | 48 + 52 |
| Domino's Pizza Group | 208 | Explanation in; 128 pages, not cut | Same | 130 | 63 + 48 |

So the honest score on unseen filings is **3 of 4 kept the explanation on the first run, and only 1 of 4 was
cut at all** (none cut exactly). The two fixes (don't start at a navigation tab; accept "has been reviewed and
approved") have only been checked on the filings that showed the problem, and on the nine above.

**How it was checked by eye.** I looked at contact sheets of page images around the start and end of what was
kept for Greggs, Wetherspoon, Marks and Spencer, Fuller's, Howdens, Halfords, Pets at Home, Card Factory,
Mitchells and Persimmon. Where a section's pages were not on a sheet I viewed, I relied on the headings in the
OCR text. Dunelm and Domino's keep everything before the auditor, so there was no boundary to check. I did not
read every kept page to confirm a reason for turnover or profit is stated on it.

### Failures and what was done

Fixed, each with a unit test on invented text:

| Failure | Seen in | Cause |
|---|---|---|
| Chairman's statement dropped | Wetherspoon | it sits outside the strategic report |
| Long report kept whole | Greggs, Fuller's, Pets at Home | no "Strategic report" heading |
| Strategic report cut to one page | Marks and Spencer | "Governance" navigation tab read as the next section |
| Only the Directors' report kept | Card Factory | a wrapped "Strategic Report" low on a page read as its heading |
| Auditor's report not found, financial review cut off | Howdens | "KPMG LLP's Independent auditor's report" |
| Strategic report missed | Persimmon | a "Strategic report" tab on a governance page |
| Approval sentence missed | Mitchells | "has been reviewed and approved"; OCR joined "64has" |

Still open:

1. **Turnover note on listed groups is unreliable.** None found for Howdens, Card Factory or Dunelm; Marks and
   Spencer gets the five-year record and Halfords the glossary of alternative performance measures. Some
   others start on the note's second page. This code was not changed.
2. **Reports with neither a heading nor the approval sentence are kept whole** (Dunelm 126 pages, Domino's
   128). Persimmon's 41 governance pages are kept for the same kind of reason.
3. **Large stylised headings can be misread** ("nancial review" for "Financial review"), so that page is only
   kept if it falls inside the strategic report or next to a readable heading.
4. **Committee "Chair's letter" pages** without "committee" near the top are taken for the chairman's (Card
   Factory, 2 pages).
5. **Cost.** Long listed reports still send 50 to 130 pages unless they are cut by a heading. If that is too
   dear for one call per filing, the next thing to try is sending the named reviews alone.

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

Long listed reports: development set 00233462, 00241882, 00502851, 01709784, 02128710, 04256886, 04457314,
08885072, 09002747; unseen set 01818486, 03853545, 04551498, 04708277.

## Used by the lookup: first real run (28 December 2026)

`sources/reasons.py` now sends these pages to Claude, one call per PDF filing.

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
  was lost this way on one run (the charity's chair's statement). Changed since; see below.
- Some records explain a budget or a financial position, not a change in a figure.

## Two-column pages (28 December 2026)

`sources/columns.py` now looks for a vertical gutter on each scanned narrative page, reads each column
on its own, and keeps the cut only if both sides read as running text (so tables are read whole).

**Not yet checked on a real scan**, including page 5 of the charity's 2024 accounts: the run that made the
change could not download the filing. Invented pages (tilted, speckled, narrow gutter) keep their
sentences together, but plain whole-page reading managed those too, so they do not reproduce the fault.

To check: download the accounts to 2024-12-31 of company 03690871 from Companies House, then

    uv run python -I scripts/page_text.py 2024-12-31.pdf 5

The chair's sentences should run unbroken and the last line should say `gutter found: True`.
