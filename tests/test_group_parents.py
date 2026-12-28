"""The parents whose group accounts include a subsidiary, and how an overseas owner is worded.
All note text here is invented."""

from datetime import date

from informant.cli import render
from informant.llm.accounts import FactsExtraction, FiguresExtraction, extract_accounts
from informant.llm.backends.base import Completion
from informant.llm.insights import build_brief
from informant.schema import (
    CompanyProfile,
    Financials,
    GroupParent,
    Identity,
    Ownership,
    ParentCompany,
)
from informant.sources.accounts_pdf import select_pages
from informant.storage import index_entry

NONE = {"name": "", "registered_office": "", "copies_from": ""}

BOTH = """27. Controlling party
The smallest group in which the results of the company are consolidated is that headed by
Bramble Midco Limited, 4 Orchard Way, Leeds, LS1 4ZZ. The largest group in which they are
consolidated is that headed by Thistle Verwaltung GmbH, incorporated in Germany. Copies of
the Thistle Verwaltung GmbH consolidated accounts can be obtained from Hafenstrasse 12, Hamburg."""

ONLY_SMALLEST = """19. Parent undertaking
The smallest group for which group accounts are drawn up is headed by Bramble Midco Limited,
registered in England and Wales."""

NO_NOTE = """12. Share capital
The company is owned by Bramble Midco Limited. 100 ordinary shares of one pound each."""


def parent(name="", registered_office="", copies_from=""):
    return {"name": name, "registered_office": registered_office, "copies_from": copies_from}


def extract(text, smallest=NONE, largest=NONE):
    def complete(system, user, schema):
        if schema is FiguresExtraction:
            return Completion(FiguresExtraction(years=[]), "test")
        return Completion(FactsExtraction(
            principal_activities="", auditor="", ultimate_controlling_party="", employees="",
            substantial_shareholders=[], smallest_group_parent=smallest,
            largest_group_parent=largest), "test")

    return extract_accounts("BRAMBLE TRADING LIMITED", select_pages([text]), date(2025, 12, 31),
                            complete)


def test_both_parents_including_an_overseas_one():
    r = extract(BOTH,
                parent("Bramble Midco Limited", "4 Orchard Way, Leeds, LS1 4ZZ"),
                parent("Thistle Verwaltung GmbH", "Germany", "Hafenstrasse 12, Hamburg"))
    assert r.smallest_group_parent == GroupParent(
        name="Bramble Midco Limited", registered_office="4 Orchard Way, Leeds, LS1 4ZZ")
    assert r.largest_group_parent == GroupParent(
        name="Thistle Verwaltung GmbH", registered_office="Germany",
        copies_from="Hafenstrasse 12, Hamburg")


def test_only_the_smallest_group():
    r = extract(ONLY_SMALLEST, parent("Bramble Midco Limited", "England and Wales"))
    assert r.smallest_group_parent.name == "Bramble Midco Limited"
    assert r.largest_group_parent is None


def test_invented_names_and_addresses_are_dropped():
    r = extract(ONLY_SMALLEST,
                parent("Bramble Midco Limited", "99 Invented Road, Leeds", "unknown"),
                parent("Nettle Holdings Inc", "England"))
    assert r.smallest_group_parent == GroupParent(name="Bramble Midco Limited")
    assert r.largest_group_parent is None


def test_no_note_means_no_parent_even_if_the_model_offers_one():
    r = extract(NO_NOTE, parent("Bramble Midco Limited"), parent("Bramble Midco Limited"))
    assert r.smallest_group_parent is None and r.largest_group_parent is None


def test_the_note_at_the_back_is_picked_over_an_earlier_passing_mention():
    passing = "The group financial statements include all subsidiaries."
    pages = select_pages([passing, passing, "Fixed assets", BOTH, "Pensions"])
    assert 4 in [p.number for p in pages if "group_parent" in p.topics]


def test_the_note_is_sent_first_so_the_size_limit_keeps_it():
    filler = "Principal activities\n" + "The company sells garden tools. " * 200
    seen = []

    def complete(system, user, schema):
        seen.append(user)
        return Completion(None, "test", ["stop"])

    extract_accounts("X", select_pages([filler, BOTH]), None, complete, max_chars=1000)
    assert "Thistle Verwaltung" in seen[-1]


def overseas_chain() -> CompanyProfile:
    return CompanyProfile(
        query="01234567",
        identity=Identity(name="BRAMBLE TRADING LIMITED", company_number="01234567"),
        ownership=Ownership(parents=[
            ParentCompany(level=1, name="Bramble Midco Limited", company_number="07654321"),
            ParentCompany(level=2, name="Thistle Verwaltung GmbH", country_registered="Germany",
                          is_ultimate=True)]),
        financials=Financials(
            smallest_group_parent=GroupParent(name="Bramble [Midco] Limited",
                                              registered_office="Leeds"),
            largest_group_parent=GroupParent(name="Thistle Verwaltung GmbH",
                                             copies_from="Hamburg")))


def test_output_says_the_uk_trail_ends_and_shows_the_group_parents():
    profile = overseas_chain()
    with render.out.capture() as captured:
        render._print_registry(profile)
    text = " ".join(captured.get().split())
    assert "Thistle Verwaltung GmbH (not on the UK register: the UK trail ends here)" in text
    assert "top of chain" not in text
    assert "Smallest group accounts: Bramble [Midco] Limited, Leeds" in text
    assert "Largest group accounts: Thistle Verwaltung GmbH (copies from Hamburg)" in text


def test_a_uk_company_with_nothing_above_it_is_still_top_of_chain():
    profile = overseas_chain()
    profile.ownership.parents = [ParentCompany(level=1, name="Bramble Midco Limited",
                                               company_number="07654321", is_ultimate=True)]
    with render.out.capture() as captured:
        render._print_registry(profile)
    assert "Bramble Midco Limited (top of chain)" in captured.get()
    assert index_entry(profile, "x.json")["ultimate_parent"] == "Bramble Midco Limited"


def test_index_and_insights_do_not_call_an_overseas_owner_the_ultimate_parent():
    profile = overseas_chain()
    entry = index_entry(profile, "x.json")
    assert entry["ultimate_parent"] is None
    assert entry["uk_trail_ends_at"] == "Thistle Verwaltung GmbH"
    text = build_brief(profile)
    assert "Thistle Verwaltung GmbH (Germany) - the UK register trail ends here" in text
    assert "Largest group accounts drawn up by" in text and "top last" not in text
