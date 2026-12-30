# The parent's group accounts on a subsidiary's record (PARENT_ACC)

A UK subsidiary that skips its own audit (Companies Act 2006 s479A) must file its parent's
consolidated accounts and annual report under its **own** company number. They appear in its
filing history as type `PARENT_ACC`.

## What The Informant does

- Lists them in `financials.parent_accounts`: year end, filing date, the register's wording, page
  count and a link. One per year end; a later filing for the same year replaces the earlier.
- Matches on `type == "PARENT_ACC"` only. The year end is read from the sentence "period ending
  dd/mm/yy"; if there is none, the filing is still listed with no year.
- Reads the explanations of results in the newest three (below). No parent figure reaches
  `periods`, `drivers`, the risk flags or the insights.
- Asks for 100 accounts-category items (was 30). These companies file about four a year, so 30
  items reached back only about seven years and cut the company's own accounts short.

## Checked, 28 December 2026

On the public register website (not the API):

| Company | PARENT_ACC filings among the newest 25 | Pages |
|---|---|---|
| 11312812 ACCA Office | year to 31/03/25 | 43 |
| 10827768 Trueman Parent A | years to 31/03/26 and 31/03/25 | 35, 40 |
| 02685939 HomeServe Enterprises | years to 31/12/25, 31/12/24, 31/12/23 | 104, 102, 99 |

## The parent's reasons

`parent_reasons` step (needs Claude; `INFORMANT_REASONS=off` turns it off). Pages are chosen as for
a company's own accounts, one model call per filing, the newest three filings, cached.

- Stored in `financials.parent_drivers` and `financials.parent_accounts_read`, never in `drivers`.
  A parent reason has no `metrics` field, so it can't be attached to the company's figures.
- Each has the parent's name and number (only if printed in the pages), the group's year end,
  currency, the parent's own name for the measure and a quote with its page.
- `scope`, decided in code:
  - `subsidiary`: the quote itself names this company (current or previous name). If the name
    without "Limited" could mean the parent ("Acme" beside "Acme Group"), the full name is needed.
  - `segment`: the reason is about a division, and a second quote names both this company and that
    division.
  - `group`: everything else. `part` still says which division the words are about, and the
    printout adds "not shown to include this company".
- Where the company's own verified figure of the same name moved the other way that year, the
  printout says so.

Not done, from the guidance in claude-config (`skills/explain-results-change/parent-accounts.md`):

- Placing a company in a segment from its activity and country. That is a judgement; here only the
  report's own words count.
- Comparing the company's size with the segment's (that needs the parent's figures, which aren't read).
- Parent accounts found any other way (the accounts note, the PSC chain). Overseas parents are
  handled separately, with the same reason checks: see [overseas-parents.md](overseas-parents.md).

## Checked, 28 December 2026

`uv run python scripts/parent_accounts_try.py <company number>` prints the raw API item and the
pages chosen, without a model call.

Run with a real API key. This settles what an earlier version of this page left open.

- The API item is as expected: `type` is `PARENT_ACC`, `description` is `legacy`, `paper_filed` is
  true, and the year end is only in `description_values.description` ("... period ending 31/03/25").
- Page selection found the parent's strategic report in both companies tried, so it wasn't changed.
- 11312812 (one filing, 43 scanned pages): pages 1 to 11 and 29 chosen; the auditor's report starts
  on page 12. 27 seconds, 5 reasons, all `group`, parent ACCA Group Limited (12554615). Checked by
  eye against the PDF: the turnover, margin, operating profit and EBITDA figures and quotes match
  page 8, the cost pressure quote matches page 4, and pages 5 to 7 hold no other reason. The scan has
  lost most decimal points ("£1 47 million", "46 38%"), and the output repeats them as they are.
- 02685939 (three filings of 99 to 104 pages): 29, 27 and 23 pages chosen, about 4 minutes, 56
  reasons: about two thirds on the whole group, the rest on named divisions, none shown to include
  this company. **Not** checked against the PDFs beyond the code's quote check.
- Companies House answered 502 to several downloads in one run; a rerun a minute later worked.
