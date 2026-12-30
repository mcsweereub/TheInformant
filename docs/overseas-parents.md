# An overseas parent's group accounts

The `overseas` step (`sources/overseas_parent.py`) finds the consolidated accounts of a parent
incorporated abroad. Where each country's accounts come from is in the
[README](../README.md#an-overseas-parents-group-accounts).

## How a parent is chosen and matched

1. Candidates, in order: the smallest and largest group parents in the accounts note, the direct and
   ultimate parents on the LEI record, then corporate controllers on the PSC register. UK ones are
   left out. The first whose accounts are found is shown, with the record that named it.
2. A match needs the legal name **and** the country. A legal form may be left off one side ("Sodexo"
   is "Sodexo S.A."), but two different forms are two companies ("X AS" is not "X ASA"). If more than
   one company fits, none is taken and they are listed.
3. A parent whose country no record gives is not looked up, and a note says so.
4. `not_found` means every source was asked. `unchecked` means one couldn't be (no SEC contact set,
   or a failed request).

## What the sources really do (checked live, 29-30 December 2026)

- **filings.xbrl.org**: `/api/entities/{LEI}/filings` works (JSON:API; each filing has `period_end`,
  `report_url`, `json_url`; 404 for an unknown LEI). It took up to 90 seconds and sometimes dropped
  the TLS connection, so requests are retried. Some companies (Ørsted) file **quarterly** reports
  there too and nothing marks them, so reports are read newest first until one covers a full year.
  Company-specific tags aren't read: Sodexo shows no operating profit.
- **Brønnøysund**: `regnskapstype=KONSERN` returns several years; 404 when there are none.
- **SEC EDGAR**: not called by the program (no contact address was available). The field names
  were read from live answers; the test fixtures use them with invented companies.

## Real subsidiaries tried

No Companies House API key was used, so the LEI record came from GLEIF as in a lookup, and the
accounts note was not read. Run with `uv run python scripts/overseas_parent_try.py NUMBER NAME`.

| UK company | Parent, and what named it | Result |
|---|---|---|
| Equinor UK Limited (01285743) | Equinor ASA, Norway (LEI) | Found. USD, IFRS, years to Dec 2023-2025; 2025 turnover 106.5bn, pre-tax 25.1bn. PDFs linked. |
| Sodexo Limited (00842846) | Sodexo S.A., France (**typed in by hand**; no LEI record of its own) | Found. EUR, IFRS, years to Aug 2025-2026; 2026 turnover 24.0bn, pre-tax 391m. |
| Scottish Power UK plc (SC117120) | Iberdrola SA, Spain (LEI) | Found. EUR, IFRS, 2024-2025; 2025 turnover 44.1bn, pre-tax 8.1bn. |
| Ørsted Power (UK) Limited (04984787) | Ørsted A/S, Denmark (LEI) | Found. DKK, IFRS, 2024-2025; 2025 turnover 73.2bn, pre-tax 6.0bn. |
| Google UK Limited (03977902) | Alphabet Inc., United States (LEI) | **Not checked**: SEC is off without a contact. Says so, with a SEC link. |
| Ford Motor Company Limited (00235446) | Ford Motor Company, United States (LEI) | The same. |
| McDonald's Restaurants Limited (01002769) | none known | No LEI record; without the accounts note no parent is known, so nothing is shown. |

The figures are as the sources give them; they were not compared with the annual reports by eye.

**Not checked:** reading the parent from a real accounts note (Companies House's public document
downloads answered with an outage notice that night); any US parent against the live SEC.

## Not built

- The parent's explanation of results (the "why") from its annual report. Only links are given.
- Dutch, French, German, Danish and Japanese national registers.
