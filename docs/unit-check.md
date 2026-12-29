# A wrong unit in scanned accounts (29 December 2026)

A wrong unit scales every row alike, so the arithmetic checks, a second OCR engine and the next
year's filing can all agree on it. The real case: a company number ("00068835") was read as a
"000" mark, and a bank's balance sheet came out 1,000 times too big and verified.

## The rule

Where the units found for a filing's statements differ, figures from a page whose **own column
headings** don't state its unit are marked unsure. Another engine or filing giving the same value
doesn't clear it, unless one of them read that unit in its headings.

"Column headings" means within 8% of the page height of the year headings. A page with no year
headings states nothing.

## How often statements differ

| Sample | Compared | Statements in different units |
|---|---|---|
| Tagged (iXBRL) accounts of random FULL / GROUP / MEDIUM companies; the tags give the exact unit | 91 of 96 filings (85 in pounds, 6 in thousands) | 0 |
| Scans of 70 random such companies, 2 filings each (140), read by Tesseract psm 4 and 6 | 236 of 280 readings | 1 reading |

The one differing reading was a misread: a charity's cash flow statement in whole pounds was taken
as millions. It only feeds the cash check, so the rule marked no figure. Of the scans with a unit
found (133), 69 had thousands, 63 pounds and 1 the misread mixture.

So no legitimate difference was found, and on these filings the rule marks nothing that was right.
The samples are small. A company that really does use two units is safe as long as its headings
are read: its figures are only marked if they aren't.

## Does it catch the real fault?

With the old pattern for "000" put back (`scripts/unit_check/oldbug.py`), on the Reliance Bank and
Methodist Insurance filings, every figure that came out 1,000 times too big was doubted and no
correct figure was. With today's code, `scripts/bank_bench` scores as before the change: 67 of 68
figures right and verified, 1 wrong but flagged.

## What it doesn't catch

- Every statement read with the same wrong unit.
- A filing where a unit was found on only one statement.
- A wrong unit read from the column headings themselves.

## Repeating it

`<research>` is `claude-config/research/pdf-accounts`. No key is needed. `bench-data/` is not
committed.

```
uv run python -I -B scripts/unit_check/fetch.py <research>/bench <research>/sample bench-data/units scans
uv run python -I -B scripts/unit_check/fetch.py <research>/bench <research>/sample bench-data/units ixbrl
uv run python -I -B scripts/unit_check/read.py <research>/sample bench-data/units
uv run python -I -B scripts/unit_check/replay.py bench-data/units
uv run python -I -B scripts/unit_check/ixbrl.py bench-data/units
```

Downloading and reading the scans took about an hour.
