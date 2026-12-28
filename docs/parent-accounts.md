# The parent's group accounts on a subsidiary's record (PARENT_ACC)

A UK subsidiary that skips its own audit (Companies Act 2006 s479A) must file its parent's
consolidated accounts and annual report under its **own** company number. They appear in its
filing history as type `PARENT_ACC`.

## What The Informant does

- Lists them in `financials.parent_accounts`: year end, filing date, the register's wording, page
  count and a link. One per year end; a later filing for the same year replaces the earlier.
- Matches on `type == "PARENT_ACC"` only. The year end is read from the sentence "period ending
  dd/mm/yy"; if there is none, the filing is still listed with no year.
- Reads nothing from the documents. No figure or reason from the parent reaches `periods`,
  `drivers`, the risk flags or the insights.
- Asks for 100 accounts-category items (was 30). These companies file about four a year, so 30
  items reached back only about seven years and cut the company's own accounts short.

## Checked, 28 December 2026

On the public register website (not the API):

| Company | PARENT_ACC filings among the newest 25 | Pages |
|---|---|---|
| 11312812 ACCA Office | year to 31/03/25 | 43 |
| 10827768 Trueman Parent A | years to 31/03/26 and 31/03/25 | 35, 40 |
| 02685939 HomeServe Enterprises | years to 31/12/25, 31/12/24, 31/12/23 | 104, 102, 99 |

## Not checked

- **The API's answer.** No API key was available. The shape assumed (`category` "accounts",
  `description` "legacy", the sentence in `description_values.description`) comes from one sample
  posted on the Companies House developer forum (streaming API, 2021). The unit tests use it.
- **What is inside the PDFs.** None was opened: the download redirects to an address too long for
  the web reading tool used. So it is **not known** whether they contain the parent's strategic
  report, or whether `narrative_pages` (`sources/accounts_pdf.py`) finds it.

The law requires the parent's consolidated annual report to be filed with them, and a parent that
isn't small normally has a strategic report in it, so it is likely there. `narrative_pages` takes
the pages before the auditor's report, which should suit an ordinary annual report. Both are
expectations, not results.

To settle both on a machine with a key:

```sh
uv run python scripts/parent_accounts_try.py 11312812
uv run python scripts/parent_accounts_try.py 02685939   # the long one
```

It prints the raw API item, the pages chosen and whether any mentions a strategic report. Compare
the page list with the PDF itself.

## Not done yet

Reading the parent's reasons for results. That needs each reason labelled as the group's, a
segment's or (only where the text names it) the subsidiary's, and kept apart from
`financials.drivers`.

## Live check, 28 December 2026

Run with `scripts/parent_accounts_try.py` against the real API. This settles the open points above.

- The item's shape is as expected: `type` is `PARENT_ACC`, `description` is `legacy`, and the year end is only
  in `description_values.description` ("... period ending 31/03/25").
- 11312812: one parent filing (year to 31 March 2025, 43 scanned pages). 12 pages chosen: the group strategic
  report (pages 4 to 8), the directors' report and the turnover note.
- 02685939: three parent filings (2023 to 2025). The newest has 104 scanned pages; 27 were chosen: the front
  part up to page 25 and the turnover note on pages 42 and 43.
- Both PDFs hold the parent's strategic report and `narrative_pages` finds it. Whether it explains the group's
  results well hasn't been read.
