"""Check the parent's group accounts on a real company: what the API returns for them, and
whether the narrative page rule finds the parent's explanation of results in the newest one.

    uv run python scripts/parent_accounts_try.py 11312812

Needs COMPANIES_HOUSE_API_KEY (from the environment or .env), and Tesseract if the PDF is a
scan. Makes no model call and saves no file. See docs/parent-accounts.md.
"""

import json
import os
import sys

from dotenv import load_dotenv

from informant.sources.accounts_pdf import PDF, narrative_document
from informant.sources.companies_house import CompaniesHouseClient
from informant.sources.companies_house.accounts import (
    HISTORY_ITEMS,
    is_parent_accounts,
    parent_accounts,
)
from informant.sources.companies_house.client import MAX_SCAN_BYTES


def main() -> None:
    load_dotenv()
    number = sys.argv[1]
    with CompaniesHouseClient(os.environ.get("COMPANIES_HOUSE_API_KEY", "")) as ch:
        items = ch.filing_history(number, limit=HISTORY_ITEMS, category="accounts")
        raw = [i for i in items if is_parent_accounts(i)]
        print(f"{len(items)} accounts-category item(s), {len(raw)} of type PARENT_ACC")
        if not raw:
            return
        print("newest PARENT_ACC item as the API gives it:")
        print(json.dumps(raw[0], indent=2))
        for held in parent_accounts(number, items):
            print(f"  year to {held.period_end}: {held.document_url}")
        data = ch.document_content(raw[0]["links"]["document_metadata"], PDF, max_bytes=MAX_SCAN_BYTES)

    pages, notes, method = narrative_document(data, progress=lambda m: print(m, flush=True))
    print(f"\n{method}: {len(pages)} narrative page(s) chosen")
    for page in pages:
        start = " / ".join(line.strip() for line in page.text.splitlines() if line.strip())[:100]
        # The console may not have every character the PDF does.
        print(f"  p.{page.number} {page.topics}: {start}".encode("ascii", "replace").decode())
    for note in notes:
        print("note:", note)
    found = any("strategic report" in " ".join(p.text.lower().split()) for p in pages)
    print("'strategic report' appears on a chosen page" if found
          else "no chosen page mentions a strategic report")


if __name__ == "__main__":
    main()
