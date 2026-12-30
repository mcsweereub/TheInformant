"""Run the overseas-parent step on real companies, without a Companies House key.

Usage: try_parent.py NUMBER NAME [--note-parent NAME --note-office TEXT]
The LEI record comes from GLEIF as in a lookup; the accounts-note parent, which a lookup
reads from the accounts, is passed in by hand.
"""

import argparse
import time

from informant.cache import PageCache
from informant.cli.render import _print_overseas_parent
from informant.schema import CompanyProfile, GroupParent, Identity
from informant.sources.gleif import fetch_lei
from informant.sources.overseas_parent import fetch_overseas_parent, parent_candidates

args = argparse.ArgumentParser()
args.add_argument("number")
args.add_argument("name")
args.add_argument("--note-parent")
args.add_argument("--note-office")
a = args.parse_args()

cache = PageCache()
profile = CompanyProfile(query=a.number, identity=Identity(company_number=a.number, name=a.name))
profile.lei = fetch_lei(a.number, a.name, cache=cache).section
print("LEI:", profile.lei.lei, profile.lei.matched_by, profile.lei.notes, profile.lei.parent_exception)
if a.note_parent:
    profile.financials.smallest_group_parent = GroupParent(name=a.note_parent,
                                                           registered_office=a.note_office)
print("candidates:", [(c.name, c.country, c.relation, c.lei, c.register_number)
                      for c in parent_candidates(profile)[0]])
started = time.monotonic()
profile.overseas_parent = fetch_overseas_parent(profile, cache=cache)
print(f"status: {profile.overseas_parent.status} in {time.monotonic() - started:.0f}s")
_print_overseas_parent(profile)
