# Charity income (job #387, 30 December 2026)

A charity's accounts have a **Statement of Financial Activities** (SoFA) where a company has a
profit and loss account. It is now read from scanned filings (`sources/scan_sofa.py`).

## What is shown

| Field | Shown as | Meaning |
|---|---|---|
| `charity_income` | Charity income | All income, donations and grants included. Not turnover. |
| `charity_net_income` | Net income/(spending) | The statement's net income/(expenditure), negative for a deficit. Not profit before tax. |

"Net movement in funds" is not used.

### The one exception: "Net movement in funds before other recognised gains"

Some statements have no net income line and print this instead. In the Charities SORP (FRS 102),
Table 2, the order is: income, expenditure, gains on investments, **net income/(expenditure)**,
transfers between funds, other recognised gains, net movement in funds. Transfers are nil in a
total column (para 4.60), so "net movement before other recognised gains" is net income, as long
as investment gains come above it.

It is read only when there is no net income/(expenditure) line, and each year's figure must:

- equal income less expenditure, plus the gains and tax printed above it, and
- have no investment (or "realised"/"unrealised") gain or loss below it.

Otherwise that year shows no net figure. "Net movement in funds before transfers" is not read.

### "Net income before ..." lines

Where there is no plain net income line, a "net income/(expenditure) before ..." or "net incoming
resources before ..." line is read. Table 2 puts investment gains **above** net income, so a year
of such a line is not shown if a non-zero investment gain or loss is printed below it ("before
gains on investments", "before transfers", or "before other recognised gains" with investment
gains under it).
Revaluations of fixed assets and pension gains below the line don't count.

- A later line that includes the gains is used instead if it is one read anyway: a net income line
  with no "before" (always preferred), or "Net movement in funds before other recognised gains"
  passing the checks above (then used for both years). Plain "Net movement in funds" is not, as it
  also holds other recognised gains, so such a statement shows no net figure.
- "Before tax" lines are shown whatever is below them.
- "Before transfers" lines were shown the same way until scan version 15 (31 December 2026).

Sources: the SORP's section 4 as published by Chartered Accountants Ireland, which is the 2015
text ([Table 2](https://charteredaccountants.ie/chariotindex/text/cc_sorp_frs102/57.html),
[transfers](https://charteredaccountants.ie/chariotindex/text/cc_sorp_frs102/75.html)). The
2019 and 2026 editions could not be fetched (30 December 2026), so they are **not checked**.

#### Before 2015 (SORP 2005)

SORP 2005 put investment gains **below** the net incoming resources total, among "other recognised
gains and losses", so "net incoming resources before transfers" leaves them out. The evidence, all
seen on 31 December 2026:

- The SORP body's [help sheet 2](https://www.charitysorp.org/documents/23956307/39136388/charity-sorp-help-sheet-2.pdf/dad618ec-9361-cdda-505f-3791a6574fd6?t=1641930025224)
  says so (**via search index**: the site refused a direct fetch).
- ACCA's [comparison of the two SORPs](https://www.accaglobal.com/an/en/technical-activities/technical-resources-search/2014/july/all-change-please.html)
  refers in its SORP 2005 column to investment gains lower down the statement (partly read through a
  summary).
- One charity's [2005/06 accounts](https://www.fote.org.uk/wp-content/uploads/2017/03/Report-and-Financial-Statements-05-061.pdf)
  run: net incoming resources before transfers, transfers, then investment gains (via search index).

**Not checked:** the text of SORP 2005 itself ([the PDF](https://www.oscr.org.uk/media/1388/sorp-2005.pdf)
could not be read by the job's tools), and no scanned filing from before 2015 (Companies House was
sending every document download to a gov.uk page). The rule only acts when a non-zero investment
gain or loss is printed below the line, so the figure it hides does leave that amount out.

A company is treated as a charity when its figures came from a SoFA, not by SIC code. Turnover and
profit figures read from its PDFs (by the OCR table rules or the LLM) are then not kept. Figures
the charity itself tagged (iXBRL) in other years stay as filed.

## Rules

- A page headed "Statement of Financial Activities" means no page is read as profit and loss.
- Columns are read only under a **Total** heading (one per year, or a single Total followed by last
  year). Unrestricted, restricted and endowment columns are never shown. No Total heading, no figure.
- In group accounts the charity's own statement is never read. Two statements that don't say whose
  they are: read, never verified.
- A statement headed "comparative" or "prior year" is skipped.
- Works on one half of a sideways page (see [side-by-side-test.md](side-by-side-test.md)).

A line with no label in the income or expenditure section is taken as its total only when the
lines above it add up to it (OCR can split a line's figures from its label).

A figure is checked by arithmetic: the fund columns add across to the Total, and income less
expenditure (with investment gains and tax) gives net income. A mismatch leaves it unverified.

## What has and hasn't been tested

- Tests use invented figures laid out like the statement.
- One drawn (not scanned) sideways page was read with real Tesseract, sharp and blurred.
- **One real charity has been checked** (below). It found the faults it was then fixed for, so it
  says nothing about how accurate an unseen charity's figures will be.

## Real filings: company 03690871 (30 December 2026)

Ten scanned filings (accounts to 2016–2025), giving 11 years. Truth is the Total column of the
consolidated statement (2015 and 2016: the only statement), read by eye from the page images.
Where a later filing restates a year, its figure is the one expected.

| Year to 31 Dec | Charity income | Net income/(spending) | Note |
|---|---|---|---|
| 2015 | 2,255,159 | (76,139) | |
| 2016 | 2,175,347 | (335,131) | net restated in 2017; first printed (295,379) |
| 2017 | 2,234,032 | (245,709) | |
| 2018 | 4,690,122 | 804,536 | income restated in 2019; first printed 3,939,022 |
| 2019 | 5,290,530 | 445,074 | |
| 2020 | 6,034,624 | 859,296 | |
| 2021 | 4,587,131 | 165,448 | both from the 2022 filing (see below) |
| 2022 | 4,745,395 | 62,410 | |
| 2023 | 3,467,430 | (812,596) | |
| 2024 | 4,088,094 | 376,462 | |
| 2025 | 3,493,394 | (120,576) | |

| Of 22 figures | Right | Wrong | Missing |
|---|---|---|---|
| Before (scan version 8) | 18 | 2 (both marked unverified) | 2 |
| After (scan version 9) | 22, none marked unverified | 0 | 0 |

Only these two figures were checked, not the net assets or cash read from the same filings.

Faults found and fixed:

- **Donations shown as total income** (2023 and 2025, sideways pages). A line's figures were read
  separately from its label, and the first unlabelled line was taken as the total.
- **A statement not found** (2016 filing, so no 2015 figures). The page-finding read gave the
  heading as "Statement of financial acti".
- **A net figure dropped** (2016 as first printed). A speck turned a comma into a semicolon. No
  wrong figure was shown, as the restated one is used.

The 2021 filing has no "net income/(expenditure)" line. It prints "Net movement in funds before
other recognised gains" (431,781), a deficit, equal to income 4,584,421 less expenditure
5,016,202 (read by eye, page 54), with only a fixed asset revaluation gain below it. Scan version
11 (10 on the job's own branch) reads it. The 2022 filing restates 2021 as 165,448, and that is still the figure shown: it has
new comparatives and counts 597,617 of revaluation and investment gains above its net line (page
59). So the restatement does not confirm (431,781); the 2021 statement's arithmetic and layout do.

All ten filings were read again with scan version 10, and again with version 12 (the "before"
line guard): the same 22 figures, none unverified. They have **not** been read again with version 15
(the guard on "before transfers" lines).

To repeat it (no key needed; `bench-data/` is gitignored; reading takes about 20 minutes):

    uv run python <claude-config>/research/pdf-accounts/bench/fetch.py bench-data 03690871
    uv run --extra scan python scripts/charity_bench/run.py bench-data/03690871

`scripts/charity_bench/` also has `pages.py` (save pages as images), `show.py` (each engine's
reading) and `debug.py` (the words and rows on one page).

## Known gaps

- Small charities filing tagged (iXBRL) accounts get no charity fields.
- Investment gains below a "before" line are recognised by their label. A label lost in the scan,
  or one worded some other way, is missed and the figure is shown without them.
- A line with no "before", such as plain "Net incoming resources", is shown even if investment
  gains are printed below it, as some pre-2015 statements may do after their transfers line.
- A statement whose only net line is "Net movement in funds before transfers", or any other
  wording not listed above, gives no net figure.
- An unlabelled total is not shown if a line above it was misread, or if the section has
  subtotals that would be counted twice.
- A statement split over two pages, the second headed "continued", loses what is on the second.
- A filing read only by the LLM (no Tesseract) shows no income figure for a charity.
- A dash read as a digit in a fund column fails that row's check, so the figure shows as unverified
  unless another check passes.
