"""The ultimate parent: the accounts first, then the PSC chain, then GLEIF, else not identified.
Companies are invented; HTTP is mocked."""

import httpx
import respx
from test_group_parents_ixbrl import Client

from informant.cli.render import _print_ultimate_parent, out
from informant.public_records import research_ultimate_parent
from informant.schema import (
    CompanyProfile,
    Controller,
    Identity,
    LegalEntity,
    LeiEntity,
    Ownership,
    ParentCompany,
)
from informant.sources.companies_house.accounts import fetch_financials
from informant.sources.gleif import API as GLEIF
from informant.sources.overseas_parent import parent_candidates
from informant.sources.ultimate_parent import find_ultimate_parent

NUMBER = "01234567"


def profile(*parents, statements=None, controllers=(), lei=None):
    p = CompanyProfile(query="x", identity=Identity(name="EXAMPLE UK LIMITED", company_number=NUMBER),
                       ownership=Ownership(parents=list(parents), controllers=list(controllers)),
                       lei=LegalEntity(ultimate_parent=lei))
    if statements is not None:
        p.financials._parent_statements = (statements, "https://accounts.example")
    return p


def company(name, level=1, number=None, country=None, top=False):
    return ParentCompany(level=level, name=name, company_number=number, country_registered=country,
                         is_ultimate=top)


def said(name, country=None, kind="parent"):
    return {"name": name, "country": country, "kind": kind, "sentence": f"The parent is {name}."}


MIDCO = company("Example Midco Limited", number="07654321", country="England")


def test_a_uk_intermediate_chain_is_followed_to_the_overseas_top():
    found = find_ultimate_parent(profile(
        MIDCO, company("Muster AG", level=2, country="Germany", top=True), statements=[]))
    assert (found.status, found.name, found.country, found.found_in) == (
        "identified", "Muster AG", "DE", "psc")
    assert "parent of its own" in found.evidence
    assert f"/company/{NUMBER}/persons-with-significant-control" in found.sources[0].url


def test_a_uk_company_at_the_top_is_not_taken_for_the_parent():
    top = company("Example Holdings Limited", number="07654321", top=True)
    found = find_ultimate_parent(profile(top), ask_gleif=False)
    assert found.status == "not_identified" and found.name is None
    assert any("doesn't show that it is the top" in n for n in found.notes)


def test_a_uk_company_at_the_top_is_taken_if_listed_or_held_by_people():
    listed = company("Example Holdings plc", number="07654321", top=True)
    assert find_ultimate_parent(profile(listed), ask_gleif=False).name == "Example Holdings plc"
    held = company("Example Holdings Limited", number="07654321", top=True)
    person = Controller(name="Ann Person", kind="individual-person-with-significant-control",
                        of_company=held.name, of_company_number="07654321")
    found = find_ultimate_parent(profile(held, controllers=[person]), ask_gleif=False)
    assert (found.name, found.country) == ("Example Holdings Limited", "GB")


def test_two_tops_give_no_parent():
    found = find_ultimate_parent(profile(company("Alpha Inc", country="USA", top=True),
                                         company("Beta SA", country="France", top=True)))
    assert found.status == "not_identified"


@respx.mock
def test_gleif_is_asked_about_the_uk_top_company():
    record = {"id": "TOPUK", "attributes": {
        "entity": {"legalName": {"name": "Example Holdings Limited"}, "legalAddress": {"country": "GB"},
                   "status": "ACTIVE"}, "registration": {"status": "ISSUED"}},
        "relationships": {"ultimate-parent": {}}}
    parent = {"id": "PARENT", "attributes": {"entity": {
        "legalName": {"name": "Muster AG"}, "legalAddress": {"country": "DE"}}}}
    respx.get(f"{GLEIF}/lei-records/TOPUK/ultimate-parent").respond(json={"data": parent})
    respx.get(f"{GLEIF}/lei-records/TOPUK/direct-parent-reporting-exception").respond(404)
    respx.get(f"{GLEIF}/lei-records").respond(json={"data": [record]})
    top = company("Example Holdings Limited", number="07654321", top=True)
    with httpx.Client() as http:
        found = find_ultimate_parent(profile(top), http=http)
    assert (found.name, found.country, found.found_in) == ("Muster AG", "DE", "gleif")
    assert "Example Holdings Limited" in found.evidence


def test_no_psc_falls_back_to_the_lei_record():
    lei = LeiEntity(lei="X", name="Nippon Widget Corporation", country="JP")
    found = find_ultimate_parent(profile(lei=lei))
    assert (found.name, found.country, found.found_in) == ("Nippon Widget Corporation", "JP", "gleif")


def test_no_psc_and_nothing_else_says_not_identified():
    p = profile(statements=[])
    events = []
    research_ultimate_parent(p, ask_gleif=False, progress=events.append)
    assert p.ultimate_parent.status == "not_identified"
    assert events[-1].message == "Parent not identified"
    with out.capture() as captured:
        _print_ultimate_parent(p)
    assert "Ultimate parent: parent not identified" in captured.get()


def test_the_accounts_come_before_the_registers():
    p = profile(company("Acme Europe BV", country="Netherlands", top=True),
                statements=[said("Acme Holdings Inc", "US")])
    p.ultimate_parent = find_ultimate_parent(p)
    found = p.ultimate_parent
    assert (found.name, found.country, found.found_in) == ("Acme Holdings Inc", "US", "accounts")
    assert found.evidence == "The parent is Acme Holdings Inc."
    assert found.sources[0].url == "https://accounts.example"
    first = parent_candidates(p)[0][0]
    assert (first.name, first.relation) == ("Acme Holdings Inc", "ultimate parent in the accounts")


def test_a_country_the_accounts_omit_comes_only_from_the_same_name():
    chain = company("Muster AG", country="Germany", top=True)
    assert find_ultimate_parent(profile(chain, statements=[said("Muster AG")])).country == "DE"
    other = find_ultimate_parent(profile(chain, statements=[said("Muster Holding AG")]))
    assert other.name == "Muster Holding AG" and other.country is None


@respx.mock
def test_an_accounts_note_naming_a_foreign_parent():
    # From the filed iXBRL to the answer: nothing on the PSC register, no LEI record.
    note = ("The ultimate parent company is Nippon Widget Corporation, a company incorporated "
            "in Japan.")
    client = Client({2025: f"<p>Note 20</p><p>{note}</p>"})
    p = profile()
    p.financials = fetch_financials(client, NUMBER)
    found = find_ultimate_parent(p, ask_gleif=False)
    assert (found.name, found.country, found.found_in) == ("Nippon Widget Corporation", "JP",
                                                           "accounts")
    assert found.evidence.endswith(note)
