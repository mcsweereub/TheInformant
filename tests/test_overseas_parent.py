"""An overseas parent's group accounts: SEC EDGAR, filings.xbrl.org and Norway's register.

The Norway and filings.xbrl.org fixtures are trimmed copies of live answers (December 2026).
The SEC ones follow the live field names with invented companies, because the SEC needs a
contact address. HTTP is mocked throughout."""

import json
from datetime import date
from pathlib import Path

import httpx
import pytest
import respx

from informant.cli.render import _print_overseas_parent
from informant.public_records import research_overseas_parent
from informant.schema import (
    CompanyProfile,
    GroupParent,
    Identity,
    LegalEntity,
    LeiEntity,
    Ownership,
    ParentCompany,
)
from informant.sources import brreg, esef_index, sec_edgar
from informant.sources.gleif import API as GLEIF
from informant.sources.gleif import _entity
from informant.sources.overseas_parent import fetch_overseas_parent, parent_candidates
from informant.sources.parent_match import ParentQuery, best_matches, country_code, name_parts

FIXTURES = Path(__file__).parent / "fixtures" / "overseas"
ORSTED = "W9NG6WMZIYEU8VEDOG48"
EQUINOR = "923609016"


def fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def profile(*, note=None, parent: LeiEntity | None = None, psc=()):
    p = CompanyProfile(query="x", identity=Identity(name="EXAMPLE UK LIMITED",
                                                    company_number="01234567"),
                       lei=LegalEntity(direct_parent=parent),
                       ownership=Ownership(parents=list(psc)))
    if note:
        p.financials.smallest_group_parent = GroupParent(name=note[0], registered_office=note[1])
    return p


# --- matching ------------------------------------------------------------------------------


def test_names_match_on_legal_form():
    assert name_parts("NOVO NORDISK A/S") == name_parts("Novo Nordisk A S") == ("novo nordisk", "as")
    assert name_parts("Merck & Co., Inc.") == ("merck and co", "inc")
    assert name_parts("Ørsted A/S") == ("orsted", "as")
    assert name_parts("EXAMPLE CORP /DE/") == ("example", "corp")
    # A form left off is fine; a different form is a different company.
    assert best_matches("Sodexo S.A.", [("SODEXO", 1), ("SODEXO ENTREPRISES", 2)]) == [1]
    assert best_matches("Equinor ASA", [("EQUINOR AS", 1)]) == []
    assert best_matches("Example Inc", [("Example Inc.", 1), ("Example", 2)]) == [1]
    # Two that fit equally well: both, so the caller takes neither.
    assert best_matches("Sodexo", [("Sodexo SA", 1), ("Sodexo SAS", 2)]) == [1, 2]


@pytest.mark.parametrize("text,code", [
    ("FR", "FR"), ("Norway", "NO"), ("Delaware, USA", "US"), ("The Netherlands", "NL"),
    ("Jersey City, New Jersey", "US"), ("St Helier, Jersey", "JE"), ("England and Wales", "GB"),
    ("6 Rue X, 92130 Issy, France", "FR"), ("Please contact us here", None), ("", None),
])
def test_country_code(text, code):
    assert country_code(text) == code


def test_gleif_keeps_an_overseas_register_number():
    record = {"id": "L" * 20, "attributes": {"entity": {
        "legalName": {"name": "EQUINOR ASA"}, "legalAddress": {"country": "NO"},
        "registeredAs": "923 609 016", "registeredAt": {"id": "RA000472"}}}}
    entity = _entity(record)
    assert (entity.company_number, entity.register_number, entity.registration_authority) == (
        None, "923 609 016", "RA000472")
    record["attributes"]["entity"]["registeredAt"] = {"id": "RA000585"}  # Companies House
    entity = _entity(record)
    assert (entity.company_number, entity.register_number) == ("923 609 016", None)


def test_candidates_are_overseas_and_merged_across_records():
    p = profile(note=("Big Holdings Inc.", None),  # no country in the note...
                parent=LeiEntity(lei="L1", name="BIG HOLDINGS INC", country="US",
                                 register_number="99"),  # ...the LEI record has it
                psc=[ParentCompany(level=1, name="UK Mid Ltd", company_number="07654321",
                                   country_registered="England"),
                     ParentCompany(level=2, name="Elsewhere GmbH", country_registered="Germany"),
                     ParentCompany(level=3, name="Mystery Holdings")])
    refs, notes = parent_candidates(p)
    assert [(r.name, r.country, r.lei) for r in refs] == [
        ("BIG HOLDINGS INC", "US", "L1"), ("Elsewhere GmbH", "DE", None)]
    assert notes == ["Mystery Holdings (registered controller (PSC)): no country is given, "
                     "so it wasn't looked up"]
    # A UK parent is not an overseas one.
    assert parent_candidates(profile(note=("Uk Top plc", "London, England")))[0] == []


# --- Norway ----------------------------------------------------------------------------------


def mock_brreg(search="brreg_search.json"):
    respx.get(brreg.ENTITIES_URL).respond(json=fixture(search))
    respx.get(f"{brreg.ENTITIES_URL}/{EQUINOR}").respond(json=fixture("brreg_entity.json"))
    respx.get(brreg.ACCOUNTS_URL.format(number=EQUINOR)).respond(
        json=fixture("brreg_group_accounts.json"))
    respx.get(brreg.YEARS_URL.format(number=EQUINOR)).respond(json=fixture("brreg_years.json"))


@respx.mock
def test_norway_group_accounts_by_name():
    mock_brreg()
    result = brreg.lookup(ParentQuery("Equinor ASA", "NO"))
    assert result.matched_name == "EQUINOR ASA" and not result.ambiguous
    newest = result.years[0]
    assert (newest.parent_name, newest.currency, newest.standard, newest.scope) == (
        "EQUINOR ASA", "USD", "IFRS", "group")
    assert newest.period_end == date(2025, 12, 31) and newest.turnover > 1e11
    assert newest.total_equity and newest.concepts["turnover"] == "sumDriftsinntekter"
    assert [y.period_end.year for y in result.years] == [2025, 2024, 2023]
    assert result.documents[0].url.endswith(f"/kopi/{EQUINOR}/2025")


@respx.mock
def test_norway_look_alikes_are_not_guessed_between():
    respx.get(brreg.ENTITIES_URL).respond(json={"_embedded": {"enheter": [
        {"navn": "NORSK EKSEMPEL AS", "organisasjonsnummer": "111111111"},
        {"navn": "NORSK EKSEMPEL ASA", "organisasjonsnummer": "222222222"}]}})
    result = brreg.lookup(ParentQuery("Norsk Eksempel", "NO"))
    assert not result.found and len(result.ambiguous) == 2


@respx.mock
def test_norway_not_found():
    respx.get(brreg.ENTITIES_URL).respond(json={"page": {"totalElements": 0}})
    result = brreg.lookup(ParentQuery("Nowhere ASA", "NO"))
    assert not result.found and not result.failed and "no Norwegian entity" in result.notes[0]
    # Found, but it files no group accounts: the company's own are not shown instead.
    mock_brreg()
    respx.get(brreg.ACCOUNTS_URL.format(number=EQUINOR)).respond(404)
    result = brreg.lookup(ParentQuery("Equinor ASA", "NO"))
    assert not result.found and "no group accounts" in result.notes[0]


# --- filings.xbrl.org -------------------------------------------------------------------------


def mock_esef(lei=ORSTED):
    respx.get(esef_index.ENTITY_URL.format(lei=lei)).respond(json=fixture("esef_filings.json"))
    respx.get(url__regex=r".*/2026-(09-30|06-30|03-31)/.*\.json").respond(
        json=fixture("esef_interim.json"))
    respx.get(url__regex=r".*/2025-12-31/.*\.json").respond(json=fixture("esef_annual.json"))


@respx.mock
def test_esef_reads_the_annual_report_not_the_quarterly_ones():
    mock_esef()
    result = esef_index.lookup(ParentQuery("ØRSTED A/S", "DK", lei=ORSTED))
    newest, before = result.years
    assert (newest.period_end, before.period_end) == (date(2025, 12, 31), date(2024, 12, 31))
    assert (newest.currency, newest.standard, newest.parent_name) == ("DKK", "IFRS", "ØRSTED A/S")
    assert newest.turnover == 73_244_000_000  # the whole group, not a segment's revenue
    assert [d.period_end for d in result.documents] == [date(2025, 12, 31), date(2024, 12, 31)]
    assert result.documents[0].url.startswith("https://filings.xbrl.org/")


@respx.mock
def test_esef_not_found_and_coverage_gap():
    respx.get(esef_index.ENTITY_URL.format(lei="L" * 20)).respond(
        404, json={"errors": [{"status": "404", "title": "Object not found"}]})
    result = esef_index.lookup(ParentQuery("Beispiel AG", "DE", lei="L" * 20))
    assert not result.found and not result.failed and "Germany" in result.notes[0]
    assert "needs" not in result.notes[0]
    assert "LEI" in esef_index.lookup(ParentQuery("Beispiel AG", "DE")).notes[0]


@respx.mock
def test_esef_retries_a_dropped_connection(monkeypatch):
    monkeypatch.setattr(esef_index, "RETRY_WAIT", 0)
    route = respx.get(esef_index.ENTITY_URL.format(lei=ORSTED))
    route.side_effect = [httpx.ConnectError("dropped"), httpx.Response(200, json={"data": []})]
    assert not esef_index.lookup(ParentQuery("X", "DK", lei=ORSTED)).failed
    assert route.call_count == 2
    route.side_effect = httpx.ConnectError("down")
    result = esef_index.lookup(ParentQuery("X", "DK", lei=ORSTED))
    assert result.failed and "lookup failed" in result.notes[0]


@respx.mock
def test_a_failed_index_is_not_waited_for_again_for_the_next_parent(monkeypatch):
    monkeypatch.setattr(esef_index, "RETRY_WAIT", 0)
    route = respx.get(url__startswith=esef_index.SITE).mock(side_effect=httpx.ConnectError("down"))
    respx.get(url__startswith=GLEIF).respond(json={"data": []})
    entity = LeiEntity(name="Other SA", country="FR", lei="969500000000000000FR")
    p = profile(parent=LeiEntity(name="First SE", country="DK", lei=ORSTED))
    p.lei.ultimate_parent = entity
    section = fetch_overseas_parent(p)
    assert section.status == "unchecked"
    assert route.call_count == esef_index.ATTEMPTS  # the first parent's tries only


# --- SEC EDGAR -------------------------------------------------------------------------------


def mock_sec():
    us = fixture("sec_submissions_us.json")
    respx.get(sec_edgar.TICKERS_URL).respond(json=fixture("sec_tickers.json"))
    respx.get(sec_edgar.ALL_NAMES_URL).respond(text="NOWHERE HOLDINGS LLC:0000009999:\n")
    respx.get(sec_edgar.SUBMISSIONS_URL.format(cik=1111)).respond(json=us)
    respx.get(sec_edgar.SUBMISSIONS_URL.format(cik=2222)).respond(
        json={**us, "name": "Example Inc.", "filings": {"recent": {}}})  # files no annual report
    respx.get(sec_edgar.FACTS_URL.format(cik=1111)).respond(json=fixture("sec_companyfacts.json"))


def test_sec_is_off_without_a_contact():
    result = sec_edgar.lookup(ParentQuery("Example Corp", "US"))  # no request is made
    assert result.failed and "INFORMANT_SEC_CONTACT" in result.notes[0]


@respx.mock
def test_sec_figures_from_annual_reports_only(monkeypatch):
    monkeypatch.setenv("INFORMANT_SEC_CONTACT", "contact@example.org")
    mock_sec()
    result = sec_edgar.lookup(ParentQuery("Example Corp", "US"))
    assert result.matched_name == "EXAMPLE CORP"
    newest, before = result.years[:2]
    assert (newest.period_end, newest.currency, newest.standard) == (date(2025, 12, 31), "USD",
                                                                     "US GAAP")
    # The quarter, the mid-year balance and the per-share figure are left out.
    assert (newest.turnover, newest.total_assets, newest.cash) == (1000, 5000, 300)
    assert before.profit_after_tax == 75  # as restated by the later filing
    assert [d.period_end for d in result.documents] == [date(2025, 12, 31), date(2024, 12, 31)]
    assert result.documents[0].url.endswith("/data/1111/000000000026000001/doc1.htm")
    sent = respx.calls[0].request.headers["user-agent"]
    assert sent.endswith("contact@example.org") and "informant" in sent


@respx.mock
def test_sec_finds_a_foreign_filer_by_its_described_country(monkeypatch):
    monkeypatch.setenv("INFORMANT_SEC_CONTACT", "contact@example.org")
    mock_sec()
    respx.get(sec_edgar.SUBMISSIONS_URL.format(cik=3333)).respond(
        json=fixture("sec_submissions_foreign.json"))
    respx.get(sec_edgar.FACTS_URL.format(cik=3333)).respond(404)
    result = sec_edgar.lookup(ParentQuery("Nordic Example A/S", "DK"))
    assert result.found and not result.years and "no tagged figures" in result.notes[0]
    # Same name, wrong country: not this company.
    assert not sec_edgar.lookup(ParentQuery("Nordic Example A/S", "NO")).found


@respx.mock
def test_sec_not_found_and_ambiguous(monkeypatch):
    monkeypatch.setenv("INFORMANT_SEC_CONTACT", "contact@example.org")
    mock_sec()
    missing = sec_edgar.lookup(ParentQuery("Absent Group Inc", "US"))
    assert not missing.found and not missing.failed and not missing.ambiguous
    twin = fixture("sec_submissions_us.json")
    for cik in (4444, 5555):
        respx.get(sec_edgar.SUBMISSIONS_URL.format(cik=cik)).respond(
            json={**twin, "name": f"TWIN {cik}"})
    result = sec_edgar.lookup(ParentQuery("Twin Holdings Inc", "US"))
    assert not result.found and result.ambiguous == ["TWIN 4444 (CIK 4444)", "TWIN 5555 (CIK 5555)"]


# --- the whole step ----------------------------------------------------------------------------


def gleif_record(lei, name, country):
    return {"id": lei, "attributes": {"entity": {
        "legalName": {"name": name}, "legalAddress": {"country": country}, "status": "ACTIVE"}}}


@respx.mock
def test_parent_from_the_accounts_note_is_found_through_its_lei():
    respx.get(f"{GLEIF}/lei-records").respond(json={"data": [
        gleif_record(ORSTED, "ØRSTED A/S", "DK"),
        gleif_record("OTHER000000000000000", "ØRSTED WIND POWER A/S", "DK")]})
    mock_esef()
    p = profile(note=("Orsted A/S", "Fredericia, Denmark"))
    events = []
    research_overseas_parent(p, progress=events.append)
    section = p.overseas_parent
    assert section.status == "found" and section.parent.lei == ORSTED
    assert section.parent.relation == "smallest group in the accounts note"
    assert section.years[0].parent_name == "Orsted A/S" and section.sources[0].name == "esef_index"
    assert events[-1].status == "done" and "2 year(s)" in events[-1].message
    assert p.financials.periods == []  # no group figure reaches the company's own
    assert CompanyProfile.model_validate_json(p.to_json()).overseas_parent == section


@respx.mock
def test_not_found_names_the_parent_its_country_and_a_register():
    respx.get(brreg.ENTITIES_URL).respond(json={})
    respx.get(f"{GLEIF}/lei-records").respond(json={"data": []})
    respx.get(sec_edgar.TICKERS_URL).respond(json={})
    respx.get(sec_edgar.ALL_NAMES_URL).respond(text="")
    with pytest.MonkeyPatch.context() as m:
        m.setenv("INFORMANT_SEC_CONTACT", "contact@example.org")
        section = fetch_overseas_parent(profile(note=("Fjord Holding AS", "Norway")))
    assert section.status == "not_found" and section.years == []
    assert section.register_url == "https://virksomhet.brreg.no/nb/oppslag/enheter"
    assert any(n.startswith("parent accounts not found: Fjord Holding AS (Norway)")
               for n in section.notes)


def test_a_source_that_was_not_asked_is_not_called_not_found():
    section = fetch_overseas_parent(profile(note=("Big Holdings Inc", "Delaware, USA")))
    assert section.status == "unchecked" and "sec.gov" in section.register_url
    assert any("not every source could be checked" in n for n in section.notes)


@respx.mock
def test_look_alike_leis_are_reported_and_none_chosen():
    respx.get(f"{GLEIF}/lei-records").respond(json={"data": [
        gleif_record("A" * 20, "Twin SA", "FR"), gleif_record("B" * 20, "TWIN S.A.", "FR")]})
    respx.get(sec_edgar.TICKERS_URL).respond(json={})
    respx.get(sec_edgar.ALL_NAMES_URL).respond(text="")
    with pytest.MonkeyPatch.context() as m:
        m.setenv("INFORMANT_SEC_CONTACT", "contact@example.org")
        section = fetch_overseas_parent(profile(note=("Twin SA", "France")))
    assert section.status == "not_found" and section.parent.lei is None
    assert len(section.ambiguous) == 2 and any("none was chosen" in n for n in section.notes)


def test_no_overseas_parent_says_nothing():
    section = fetch_overseas_parent(profile())
    assert section.status is None and section.parent is None and section.notes == []


@respx.mock
def test_printout_labels_the_figures_as_the_groups(capsys):
    mock_brreg()
    p = profile(parent=LeiEntity(lei="L1", name="EQUINOR ASA", country="NO",
                                 register_number="923 609 016"))
    research_overseas_parent(p)
    _print_overseas_parent(p)
    text = capsys.readouterr().out
    for wanted in ("EQUINOR ASA, Norway", "NOT this company's", "USD", "IFRS", "2025-12-31"):
        assert wanted in text
