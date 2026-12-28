"""List Companies House's public daily accounts files (no key).

    uv run python scripts/group_note_sample/list_daily.py
"""

import re

import httpx

BASE = "https://download.companieshouse.gov.uk"

r = httpx.get(f"{BASE}/en_accountsdata.html", headers={"User-Agent": "personal-research-bench/0.1"},
              timeout=60, follow_redirects=True)
r.raise_for_status()
for name, size in re.findall(r'href="(Accounts_Bulk_Data[^"]+\.zip)"[^>]*>[^<]*</a>\s*(\([^)]*\))?', r.text):
    print(name, size)
