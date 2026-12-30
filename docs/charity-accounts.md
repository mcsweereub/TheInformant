# Charity income (job #387, 30 December 2026)

A charity's accounts have a **Statement of Financial Activities** (SoFA) where a company has a
profit and loss account. It is now read from scanned filings (`sources/scan_sofa.py`).

## What is shown

| Field | Shown as | Meaning |
|---|---|---|
| `charity_income` | Charity income | All income, donations and grants included. Not turnover. |
| `charity_net_income` | Net income/(spending) | The statement's net income/(expenditure), negative for a deficit. Not profit before tax. |

"Net movement in funds" is not used.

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

A figure is checked by arithmetic: the fund columns add across to the Total, and income less
expenditure (with investment gains and tax) gives net income. A mismatch leaves it unverified.

## What has and hasn't been tested

- Tests use invented figures laid out like the statement.
- One drawn (not scanned) sideways page was read with real Tesseract, sharp and blurred: both
  figures for both years were right. This found one fault (the row of years kept as figures).
- **No real filing has been read.** The download of company 03690871's accounts from the public
  Companies House pages was redirected to a gov.uk page on every attempt. Accuracy on real scans is
  unknown; check 03690871 before relying on it:

      uv run informant lookup 03690871

## Known gaps

- Small charities filing tagged (iXBRL) accounts get no charity fields.
- A statement split over two pages, the second headed "continued", loses what is on the second.
- A filing read only by the LLM (no Tesseract) shows no income figure for a charity.
- A dash read as a digit in a fund column fails that row's check, so the figure shows as unverified
  unless another check passes.
