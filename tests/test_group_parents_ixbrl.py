"""The group accounts parents read from tagged (iXBRL) accounts. All note text is invented."""

import pytest

from informant import pipeline
from informant.llm.accounts import ParentsExtraction, extract_group_parents
from informant.llm.backends.base import Completion
from informant.schema import CompanyProfile, GroupParent, Identity
from informant.sources.companies_house.accounts import IXBRL, fetch_financials
from informant.sources.group_note import MAX_CHARS, group_note

NONE = {"name": "", "registered_office": "", "copies_from": ""}

BOTH = """<p>27. Controlling party</p>
<p>The smallest group in which the results of the company are consolidated is that headed by
<span>Bram</span><span>ble Midco Limited</span>, 4 Orchard Way, Leeds, LS1 4ZZ.</p>
<p>The largest group in which they are consolidated is that headed by Thistle Verwaltung GmbH,
incorporated in Germany. Copies of its consolidated accounts can be obtained from
Hafenstrasse 12, Hamburg.</p>"""

ONLY_SMALLEST = """<p>19. Parent undertaking</p>
<p>The smallest group for which group accounts are drawn up is headed by Bramble Midco Limited,
registered in England and Wales.</p>"""

OVERSEAS = """<div>The company's results are included in the consolidated financial statements of
Thistle Holding B.V., Kanaalweg 3, Utrecht, the Netherlands.</div>"""

NO_NOTE = """<p>12. Share capital</p>
<p>The company is owned by Bramble Midco Limited. 100 ordinary shares of one pound each.</p>"""


def document(body: str) -> str:
    return f"""<html><head><title>Accounts</title></head><body>
<div style="display:none"><ix:header><ix:hidden>hidden smallest group data</ix:hidden></ix:header></div>
<xbrli:context id="c"><xbrli:period><xbrli:instant>2025-12-31</xbrli:instant></xbrli:period></xbrli:context>
<p><ix:nonFraction name="core:Equity" contextRef="c">100</ix:nonFraction>
<ix:nonFraction name="core:CurrentAssets" contextRef="c">200</ix:nonFraction></p>
{body}</body></html>"""


def parent(name="", registered_office="", copies_from=""):
    return {"name": name, "registered_office": registered_office, "copies_from": copies_from}


def answering(smallest=NONE, largest=NONE, calls=None):
    def complete(system, user, schema):
        if calls is not None:
            calls.append(user)
        return Completion(ParentsExtraction(smallest_group_parent=smallest,
                                            largest_group_parent=largest), "test")

    return complete


def read(body, smallest=NONE, largest=NONE):
    return extract_group_parents("BRAMBLE TRADING LIMITED", group_note(document(body)),
                                 answering(smallest, largest))


def test_both_parents_with_a_name_split_across_tags():
    r = read(BOTH, parent("Bramble Midco Limited", "4 Orchard Way, Leeds, LS1 4ZZ"),
             parent("Thistle Verwaltung GmbH", "Germany", "Hafenstrasse 12, Hamburg"))
    assert r.smallest_group_parent == GroupParent(
        name="Bramble Midco Limited", registered_office="4 Orchard Way, Leeds, LS1 4ZZ")
    assert r.largest_group_parent == GroupParent(
        name="Thistle Verwaltung GmbH", registered_office="Germany",
        copies_from="Hafenstrasse 12, Hamburg")


def test_only_the_smallest_group_and_invented_values_are_dropped():
    r = read(ONLY_SMALLEST, parent("Bramble Midco Limited", "99 Invented Road"),
             parent("Nettle Holdings Inc"))
    assert r.smallest_group_parent == GroupParent(name="Bramble Midco Limited")
    assert r.largest_group_parent is None


def test_an_overseas_parent():
    both = parent("Thistle Holding B.V.", "Kanaalweg 3, Utrecht, the Netherlands")
    r = read(OVERSEAS, both, both)
    assert r.smallest_group_parent == r.largest_group_parent == GroupParent(
        name="Thistle Holding B.V.", registered_office="Kanaalweg 3, Utrecht, the Netherlands")


def test_no_note():
    assert group_note(document(NO_NOTE)) is None


def test_a_long_document_keeps_the_note_and_stays_short():
    filler = "<p>The group accounts are available to members.</p>" + "<p>Stock.</p>" * 400
    note = group_note(document(filler * 8 + BOTH + filler * 8))
    assert "Thistle Verwaltung" in note
    assert len(note) < MAX_CHARS + 200


class Client:
    def __init__(self, bodies):
        self.bodies, self.read = bodies, []

    def filing_history(self, number, **_):
        return [{"type": "AA", "date": f"{year + 1}-05-01",
                 "description": "accounts-with-accounts-type-small",
                 "description_values": {"made_up_date": f"{year}-12-31"},
                 "links": {"document_metadata": f"https://x/{year}"}} for year in self.bodies]

    def document_formats(self, url):
        return [IXBRL]

    def document_content(self, url, kind):
        self.read.append(url)
        return document(self.bodies[int(url.rsplit("/", 1)[1])])


class Cache(dict):
    def put(self, key, value):
        self[key] = value


def test_only_the_latest_note_is_kept_and_it_is_cached():
    client, cache = Client({2025: ONLY_SMALLEST, 2024: BOTH}), Cache()
    note = fetch_financials(client, "01234567", cache)._group_note[0]
    assert "Bramble Midco" in note and "Thistle" not in note and "hidden" not in note
    assert fetch_financials(client, "01234567", cache)._group_note[0] == note
    assert len(client.read) == 2


def test_an_older_years_note_is_not_used():
    assert fetch_financials(Client({2025: NO_NOTE, 2024: BOTH}), "01234567")._group_note is None


def test_an_old_cache_entry_is_read_again_for_the_latest_only():
    client, cache = Client({2025: ONLY_SMALLEST, 2024: BOTH}), Cache()
    fetch_financials(client, "01234567", cache)
    del cache["https://x/2025"]["group_note"]
    assert fetch_financials(client, "01234567", cache)._group_note
    assert client.read[2:] == ["https://x/2025"]


def test_the_pipeline_fills_the_profile(monkeypatch):
    profile = CompanyProfile(query="01234567", identity=Identity(
        name="BRAMBLE TRADING LIMITED", company_number="01234567"))
    profile.financials = fetch_financials(Client({2025: ONLY_SMALLEST}), "01234567")
    complete = answering(parent("Bramble Midco Limited"))
    monkeypatch.setattr(pipeline, "make_complete", lambda cache=None: (complete, "test"))
    events = []
    pipeline.research_ixbrl_parents(profile, progress=events.append)
    assert profile.financials.smallest_group_parent.name == "Bramble Midco Limited"
    assert [(e.stage, e.status) for e in events] == [("accounts_parents", "started"),
                                                     ("accounts_parents", "done")]


def test_the_pipeline_does_nothing_without_a_note(monkeypatch):
    monkeypatch.setattr(pipeline, "make_complete", lambda **_: 1 / 0)
    profile = CompanyProfile(query="x", identity=Identity(name="X"))
    events = []
    pipeline.research_ixbrl_parents(profile, progress=events.append)
    assert events == []


@pytest.mark.parametrize("sentence", [
    "The financial statements of the company are consolidated into the financial statements of "
    "Thistle Holdings Limited.",
    "The company's results are consolidated in the financial statements of Thistle Holdings Limited.",
    "The parent company Thistle Holdings Limited, prepared consolidated financial statements.",
    "Our parent undertaking, Thistle Holdings Limited, prepares group accounts.",
])
def test_notes_worded_without_group_before_the_accounts(sentence):
    r = read(f"<p>{sentence}</p>", parent("Thistle Holdings Limited"))
    assert r.smallest_group_parent == GroupParent(name="Thistle Holdings Limited")


def test_the_impairment_policys_smallest_group_of_assets_is_not_a_note():
    body = ("<p>A cash-generating unit is the smallest identifiable group of assets that "
            "includes the asset.</p>")
    assert group_note(document(body)) is None


def test_a_website_mentioned_without_its_address_is_not_an_address():
    body = ("<p>The accounts are consolidated into the financial statements of Thistle plc and "
            "are available from the company's website, or at www.thistle.example.</p>")
    r = read(body, parent("Thistle plc", copies_from="the company's website"),
             parent("Thistle plc", copies_from="www.thistle.example"))
    assert r.smallest_group_parent == GroupParent(name="Thistle plc")
    assert r.largest_group_parent.copies_from == "www.thistle.example"


def test_a_name_with_no_long_word_must_appear_whole():
    body = "<p>The smallest group for which group accounts are drawn up is headed by QZ p.l.c.</p>"
    r = read(body, parent("QZ p.l.c."), parent("QX p.l.c."))
    assert r.smallest_group_parent == GroupParent(name="QZ p.l.c.")
    assert r.largest_group_parent is None


def test_the_model_is_told_what_to_do_when_neither_smallest_nor_largest_is_said():
    seen = []

    def complete(system, user, schema):
        seen.append(system)
        return Completion(None, "test")

    extract_group_parents("BRAMBLE TRADING LIMITED", "note", complete)
    assert "give that parent as the smallest, and leave the largest empty" in seen[0]


def test_a_passage_cached_by_an_older_pattern_is_read_again():
    client, cache = Client({2025: ONLY_SMALLEST}), Cache()
    fetch_financials(client, "01234567", cache)
    del cache["https://x/2025"]["group_note_version"]
    cache["https://x/2025"]["group_note"] = None
    assert fetch_financials(client, "01234567", cache)._group_note
    assert len(client.read) == 2
