# Figures shown as checked at the wrong scale (job #454, scan version 15)

A wrong unit scales every row alike, so the sums, a second OCR engine and next year's accounts can all
agree on it. Four real filings showed this.

| Company | What was shown | Cause | Now |
|---|---|---|---|
| 12348752 | Net assets of £1.9 trillion | "AFM" (the company's name) read as a misread "£m" | £1,948,322 |
| 13453712 | Operating profit 567m for 56.7m | The scan lost decimal points | 56.7m |
| 00102498 (BP) | Net assets $74,000; turnover from a joint venture note | "$ million" not joined; a numbered note outranked the statement | $74bn, from the group statements |
| 00102498 (BP) | 2022's figures shown as 2023's | A ruled line made "2024" read as "2024]" | 2023's figures |
| 14291666 | Dollars labelled pounds | "USD'000" not recognised | USD |

## Rules added

- A figure is checked only if some filing that prints it states the unit in its column headings.
- Nothing of 1 trillion or more is checked (customers' deposits: 5 trillion).
- "e" or "f" count as a misread "£" only at the start of a word.
- Signs over the columns, or the same unit over each column, beat a unit found elsewhere on the page.
- In millions: a number and a lone digit close after it are joined ("233 9"). A whole number in a table that
  mostly has decimals is not checked, and gives way to another engine that kept the point.
- Year headings survive specks and ruled lines, and a newest year printed a line higher is kept.
- A page headed by a numbered note ("16. Investments in joint ventures") ranks below the others.
- A year's source link is the filing most of its figures came from. `pages` are that filing's, and a note
  names figures taken from another.

## Results

Same downloads and method as [group-or-company-sheet.md](group-or-company-sheet.md). The rules were written
from these filings, so **this is not an unseen test**.

- **Four faulty filings:** every changed figure was compared with its page.
- **70 sampled companies, 140 filings:** 921 figures before, 939 after. All 873 checked before are still
  checked, with the same values. The 18 new ones are 13447871 (euros), whose unit "(€ in millions)" was not
  recognised before; all match the pages.

## Still wrong

- 12348752, year to January 2025: the group's cash is labelled "Bank and cash balances", which isn't read,
  so the parent company's own cash (£13,008) is shown beside the group's other figures.
- 13453712, year to April 2026: no statement pages are found.
