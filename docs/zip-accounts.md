# Accounts filed as a ZIP (ESEF)

Checked 28 December 2026 with J Sainsbury (00185647), WH Smith (05202036) and DFS Furniture
(07236769).

## What Companies House offers

- The public filing history shows **Download ZIP** only for these filings. Seen: Sainsbury's
  years to March 2025 and February 2026, WH Smith's to August 2025, DFS's to June 2025 and June
  2026. Sainsbury's and DFS's 2024 accounts were still PDFs.
- Each ZIP is an ESEF report package of 4-5 MB: one XHTML annual report (15-20 MB unpacked,
  converted from PDF by pdf2htmlEX) with the consolidated statements tagged as iXBRL, plus
  taxonomy files.
- Document API: the [specification](https://developer-specs.company-information.service.gov.uk/document.api.ch.gov.uk-specifications/swagger-2.0/spec/swagger.json)
  lists `application/zip` as a content type, and Companies House
  [announced it](https://forum.companieshouse.gov.uk/t/documentmetadata-resource-specification-update/11365)
  in April 2025 for complex account packages.
- **Not checked:** what the API's metadata actually lists for these three filings (that needs an
  API key, which this check didn't use). In particular whether a PDF is offered as well. The code
  works either way.

## What the lookup did before

From reading the code, not from a live run:

- It looked only for `application/xhtml+xml`, so a ZIP filing was taken for a scanned PDF. The
  newest figures were not read, with a note wrongly saying "filed as a PDF only".
- The scan reader, the annual-report step and the reasons step then asked for a PDF. With none
  offered, those downloads fail and leave a note. The newest year or two of figures and
  explanations were **lost**, and the newest ones shown came from an older PDF year.
- The one possible rescue was finding the annual report on the company's website, which gives
  unverified LLM-read figures and no reasons.

## What it does now

`sources/esef.py` opens the ZIP.

| What | From a ZIP filing |
|---|---|
| Figures | Read from the tags, exact, like any iXBRL filing (`method: ixbrl`) |
| Political donations statement | From the report's text |
| Why results changed | From the report's text, page by page; no OCR |
| Activities, auditor, parents, shareholders | The `accounts_pdf` step reads the filed report itself (needs an LLM) |
| `latest_filing_format` | `esef` (new value) |
| Source link | The ZIP download |

A ZIP that can't be read produces a "could not be read" note (or falls back to the PDF if one is
offered). Readings cached by the old code with no figures are read again.

The ZIP is untrusted: nothing is extracted to disk, only the report documents are opened, the
download and the unpacked report are each capped at 100 MB, at most 2,000 files are accepted,
and an absurd scale on a tagged figure is ignored. The download is held in memory before its
size is checked, as PDFs already are.

## Measured

Figures from the new code (GBP millions, latest year / comparative):

| | Turnover | Operating profit | Profit before tax | Net assets |
|---|---|---|---|---|
| Sainsbury's | 33,647 / 32,772 | 897 / 890 | 619 / 607 | 6,150 / 6,765 |
| WH Smith | 1,553 / 1,473 | 49 / 113 | 2 / 65 | 188 / 422 |
| DFS | 1,057.5 / 1,030.3 | 75.2 / 71.1 | 43.7 / 32.9 | 288.4 / 252.2 |

Sainsbury's turnover and WH Smith's profit before tax match the figures printed in the report's
text; the rest weren't compared by hand. Reading one filing took 30-50 s and about 250 MB of
Python memory on this laptop.

## Limits

- The LLM steps (reasons, `accounts_pdf`) were not run on these reports. The reasons step would
  send 53-74 pages per filing, chosen by the same rules as for PDFs.
- Only the consolidated statements are tagged, so there are no company-only figures.
- A figure the company didn't tag is missing: no gross profit for WH Smith, no employee number
  for DFS.
- A parent's group accounts filed as a ZIP on a subsidiary's record can be read for reasons, but
  their link still points at a PDF. None was seen.
- A report not converted by pdf2htmlEX is cut into pieces of about 3,000 characters instead of
  pages, so page numbers in citations are not real pages. None was seen.
