"""Find a Tender: the local index of awards, and merging it with Contracts Finder. Every
record here is made up."""

import gzip
import json
from datetime import timedelta

import pytest
import respx

from informant.schema import utcnow
from informant.sources import find_a_tender as fts
from informant.sources.contracts import SEARCH_URL, contracts_material, fetch_contracts

NUMBER, NAME = "01234567", "EXAMPLE TRADING LIMITED"


def party(pid, name, number=None, scheme="GB-COH"):
    p = {"id": pid, "name": name, "roles": ["supplier"]}
    if number is not None:
        p["identifier"] = {"scheme": scheme, "id": number, "legalName": name}
    return p


def doc(notice, kind, published):
    return {"id": notice, "noticeType": kind, "datePublished": published}


def record(ocid, suppliers, *, date="2025-06-01T10:00:00+01:00", title="IT kit",
           buyer="Home Office", awarded="2025-05-20", value=None, notice="000001-2025",
           framework=False, contract=True, award_id="1", status="active"):
    award = {"id": award_id, "status": status, "suppliers": [{"id": p["id"], "name": p["name"]}
                                                             for p in suppliers],
             "documents": [doc(notice, "UK6", date)]}
    signed = {"id": "1", "awardID": award_id, "title": title,
              "dateSigned": f"{awarded}T00:00:00Z",
              "value": value or {"amount": 1000, "currency": "GBP"}}
    return {"ocid": ocid, "id": f"{ocid}-{date}", "date": date, "tag": ["compiled"],
            "buyer": {"name": buyer}, "parties": suppliers, "awards": [award],
            "contracts": [signed] if contract else [],
            "tender": {"title": title, "techniques": {"hasFrameworkAgreement": framework}}}


def gz(path, *records):
    with gzip.open(path, "wt", encoding="utf-8") as f:
        for r in records:
            f.write((r if isinstance(r, str) else json.dumps(r)) + "\n")
    return path


@pytest.fixture
def index(tmp_path):
    def build(*records):
        store = fts.AwardStore(tmp_path / "fts.sqlite")
        store.build([gz(tmp_path / "2025.jsonl.gz", *records)])
        return store
    return build


def found(store, number=NUMBER, name=NAME):
    return [r["ocid"] for r in store.awards_to(number, name)]


def test_matches_by_company_number_whatever_the_name(index):
    store = index(record("a", [party("s1", "Trading As Something Else", "1234567")]))
    assert found(store) == ["a"]  # the leading zero is restored


def test_falls_back_to_the_name_when_there_is_no_number(index):
    store = index(record("a", [party("s1", "Example Trading Ltd")]),
                  record("b", [party("s2", "Example Trading (North)", "00948470", scheme=None)]),
                  record("c", [party("s3", "Example Trading Group Ltd")]))
    assert sorted(found(store)) == ["a", "b"]


@pytest.mark.parametrize("junk", ["Example Trading Ltd", "002295904", "IP31881R", "00000000", ""])
def test_junk_company_number_is_ignored(index, junk):
    store = index(record("a", [party("s1", "Example Trading Ltd", junk)]))
    assert found(store) == ["a"]


def test_a_different_company_number_rejects_a_name_match(index):
    store = index(record("a", [party("s1", "Example Trading Ltd", "07654321")]))
    assert found(store) == []


@pytest.mark.parametrize("framework_per_award", [False, True])
def test_multi_supplier_framework(index, framework_per_award):
    ours, theirs = party("s1", "Example Trading Ltd", NUMBER), party("s2", "Other Ltd")
    value = {"amount": 9_000_000, "currency": "GBP"}
    r = record("a", [ours, theirs], value=value, framework=True)
    if framework_per_award:  # each supplier under its own award
        r["awards"] = [{"id": "1", "suppliers": [{"id": "s1"}]},
                       {"id": "2", "suppliers": [{"id": "s2"}]}]
    section = fetch_contracts("X", company_number=NUMBER, find_a_tender=index(r))
    assert section.found == 1 and section.items[0].suppliers == 2
    assert section.sole_supplier_value is None


def test_uk5_then_uk7_is_one_award_from_the_latest_release(index):
    ours = party("s1", "Example Trading Ltd", NUMBER)
    uk5 = record("a", [ours], contract=False, status="pending", notice="000001-2025",
                 date="2025-03-01T09:00:00Z")
    uk5["awards"][0]["value"] = {"amountGross": 1200, "currency": "GBP"}
    uk5["awards"][0]["title"] = "Data centre"
    uk7 = record("a", [ours], notice="000002-2025", date="2025-03-20T09:00:00Z",
                 title="Data centre", value={"amount": 1000, "currency": "GBP"})
    for order in ((uk5, uk7), (uk7, uk5)):
        rows = index(*order).awards_to(NUMBER, NAME)
        assert [(r["notice"], r["value"], r["vat"]) for r in rows] == [("000002-2025", 1000, 0)]
    # before the contract exists: the VAT-inclusive figure, marked, dated by the notice
    (early,) = index(uk5).awards_to(NUMBER, NAME)
    assert (early["value"], early["vat"], early["awarded"]) == (1200, 1, "2025-03-01")


def test_merged_record_links_the_latest_notice(index):
    r = record("a", [party("s1", "Example Trading Ltd", NUMBER)], notice="000001-2025",
               date="2025-03-01T09:00:00Z")
    r["contracts"][0]["documents"] = [doc("000002-2025", "UK7", "2025-03-20T09:00:00Z")]
    section = fetch_contracts("X", company_number=NUMBER, find_a_tender=index(r))
    assert section.items[0].url == "https://www.find-tender.service.gov.uk/Notice/000002-2025"


def test_older_notices_without_documents_and_failed_awards(index):
    ours = party("s1", "Example Trading Ltd")
    old = record("a", [ours], award_id="029552-2021-1")
    del old["awards"][0]["documents"]
    lost = record("b", [ours], status="unsuccessful")
    store = index(old, lost, "not json")
    assert [(r["ocid"], r["notice"]) for r in store.awards_to(NUMBER, NAME)] == [("a", "029552-2021")]


def finder_notice(id, title, awarded):
    return {"item": {"id": id, "title": title, "organisationName": "Home Office",
                     "awardedSupplier": "Example Trading Ltd", "awardedValue": 1000,
                     "awardedDate": f"{awarded}T00:00:00Z"}}


@respx.mock
def test_an_award_on_both_sources_is_listed_once(index):
    respx.post(SEARCH_URL).respond(json={"hitCount": 1, "noticeList": [
        finder_notice("cf1", "IT Kit.", "2025-05-20")]})
    ours = party("s1", "Example Trading Ltd", NUMBER)
    store = index(record("a", [ours]),  # the same award
                  record("b", [ours], awarded="2025-07-01", notice="000009-2025",
                         value={"amountGross": 600, "currency": "GBP"}))
    section = fetch_contracts(NAME, company_number=NUMBER, find_a_tender=store)
    assert section.found == 2 and section.sole_supplier_value == 1600
    assert [s.name for s in section.items[1].sources] == ["contracts_finder", "find_a_tender"]
    assert section.items[1].url.endswith("/cf1") and section.items[1].reference == "a/1"
    assert section.items[0].reference == "b/1" and section.items[0].value_includes_vat
    assert section.top_buyers == {"Home Office": 2}
    assert [s.name for s in section.sources] == ["contracts_finder", "find_a_tender"]
    assert "£600 including VAT" in contracts_material(section).text


@respx.mock
def test_find_a_tender_still_answers_when_contracts_finder_fails(index):
    respx.post(SEARCH_URL).respond(500)
    store = index(record("a", [party("s1", "Example Trading Ltd")]))
    section = fetch_contracts(NAME, company_number=NUMBER, find_a_tender=store)
    assert section.found == 1 and "Contracts Finder search failed" in section.notes[0]
    assert [s.name for s in section.sources] == ["find_a_tender"]


@respx.mock
def test_downloads_each_year_and_refreshes_weekly(tmp_path, monkeypatch):
    today = utcnow().replace(year=2026, month=12, day=28)
    monkeypatch.setattr(fts, "utcnow", lambda: today)
    ours = party("s1", "Example Trading Ltd", NUMBER)
    routes = []
    for year, ocid in ((2025, "a"), (2026, "b")):
        body = gz(tmp_path / f"{ocid}.gz", record(ocid, [ours])).read_bytes()
        routes.append(respx.get(fts.DOWNLOAD_URL.format(year=year)).respond(content=body))
    store = fts.AwardStore(tmp_path / "data" / "fts.sqlite")
    assert fts.keep_current(store) is None
    assert sorted(found(store)) == ["a", "b"]
    assert fts.keep_current(store) is None and routes[0].call_count == 1  # still fresh
    assert [p.name for p in store.path.parent.iterdir()] == ["fts.sqlite"]  # downloads removed

    monkeypatch.setattr(fts, "utcnow", lambda: today + timedelta(days=8))  # January 2027
    new_year = respx.get(fts.DOWNLOAD_URL.format(year=2027)).respond(404)
    assert fts.keep_current(store) is None and new_year.called and routes[0].call_count == 2

    monkeypatch.setattr(fts, "utcnow", lambda: today + timedelta(days=30))
    routes[1].respond(content=b"\x1f\x8b\x08\x00 cut off")
    note = fts.keep_current(store)
    assert "using the copy from 2027-01-05" in note and sorted(found(store)) == ["a", "b"]


@respx.mock
def test_a_failed_first_download_is_a_note(tmp_path):
    respx.get(url__startswith="https://data.open-contracting.org/").respond(503)
    store = fts.AwardStore(tmp_path / "fts.sqlite")
    assert "its awards are missing" in fts.keep_current(store)
    assert not store.exists()
