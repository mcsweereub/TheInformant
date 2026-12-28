"""The parent's reasons: who each is about, and that they never mix with the company's own.
All page texts are invented, and the Claude call is faked."""

from datetime import date

from informant import pipeline
from informant.cache import AccountsCache
from informant.cli.render import _print_registry
from informant.llm.backends.base import Completion
from informant.llm.parent_reasons import (
    ParentExtraction,
    ParentReason,
    check_parent_reasons,
    names_company,
)
from informant.schema import CompanyProfile, FinancialPeriod, Financials, Identity, ParentAccounts
from informant.sources import reasons as reasons_source
from informant.sources.accounts_pdf import PdfPage

YEAR = date(2025, 3, 31)
URL = "https://example.test/parent.pdf"
SUB = "Widget Depots Limited"
WHOLE = "Group turnover rose from £80m to £90m because demand for widgets grew strongly."
EUROPE = "Turnover in the Europe division fell because a large contract there ended in May."
MEMBER = "The Europe division, which includes Widget Depots Limited, sells spare parts."
NAMED = "Widget Depots moved to a larger warehouse, which raised its operating costs."
PAGE = "\n".join(["Acme Holdings Group Limited (registered number 01234567)",
                  "Group strategic report for the year ended 31 March 2025", WHOLE, EUROPE, MEMBER, NAMED])
PAGES = [(4, PAGE)]


def record(**changes) -> ParentReason:
    values = {"year_end": "2025-03-31", "measure": "turnover", "direction": "up", "from_value": "£80m",
              "to_value": "£90m", "reason": "Demand for widgets grew.", "cause": "outside",
              "quote": WHOLE, "about": "group"} | changes
    return ParentReason(**values)


def europe(**changes) -> ParentReason:
    return record(**({"direction": "down", "reason": "A large contract ended.", "quote": EUROPE,
                      "about": "part", "part": "Europe", "from_value": "", "to_value": ""} | changes))


def extraction(*records, **changes) -> ParentExtraction:
    values = {"parent_name": "Acme Holdings Group Limited", "parent_number": "01234567",
              "accounts_year_end": "2025-03-31", "currency": "GBP", "reasons": list(records)} | changes
    return ParentExtraction(**values)


def check(*records, periods=(), filed_for=YEAR, **changes):
    return check_parent_reasons(extraction(*records, **changes), PAGES, filed_for, URL, [SUB],
                                list(periods))


def own(year: int, turnover: float, **more) -> FinancialPeriod:
    return FinancialPeriod(period_end=date(year, 3, 31), turnover=turnover, **more)


# --- scope ----------------------------------------------------------------------------------


def test_a_group_reason_is_labelled_the_groups_and_carries_who_said_it():
    (d,) = check(record()).drivers
    assert (d.scope, d.part, d.parent_name, d.parent_number, d.currency) == \
        ("group", None, "Acme Holdings Group Limited", "01234567", "GBP")
    assert d.citations[0].page == 4 and not hasattr(d, "metrics")


def test_subsidiary_only_when_the_quote_names_it():
    named = record(about="subsidiary", quote=NAMED, measure="operating costs", from_value="",
                   to_value="", reason="It moved to a larger warehouse.")
    claimed = record(about="subsidiary")  # the model says so, the words don't
    assert [d.scope for d in check(named, claimed).drivers] == ["subsidiary", "group"]


def test_a_quote_naming_it_in_a_remark_about_the_group_stays_the_groups():
    (d,) = check(record(about="group", quote=MEMBER, measure="spare parts", reason="It sells parts.",
                        direction="context", from_value="", to_value="")).drivers
    assert d.scope == "group"


def test_a_segment_needs_words_that_place_the_company_in_it():
    (held,) = check(europe(membership_quote=MEMBER)).drivers
    assert (held.scope, held.part, held.membership.quote) == ("segment", "Europe", MEMBER)
    for quote in ("", EUROPE, "Widget Depots Limited is part of the Europe division of the group."):
        (d,) = check(europe(membership_quote=quote)).drivers  # none, unnamed, not in the pages
        assert (d.scope, d.part, d.membership) == ("group", "Europe", None)


def test_a_division_the_page_does_not_mention_is_not_recorded():
    (d,) = check(europe(part="Asia", membership_quote=MEMBER)).drivers
    assert (d.scope, d.part) == ("group", None)


def test_names_that_could_mean_the_parent_need_the_full_registered_name():
    assert names_company("Widget Depots opened a site", [SUB], "Acme Holdings Limited")
    assert not names_company("Widget Depotsville opened", [SUB], None)
    assert not names_company("Acme grew this year", ["Acme Limited"], "Acme Group Limited")
    assert names_company("Acme Limited grew this year", ["Acme Limited"], "Acme Group Limited")
    assert not names_company("Acme Services grew", ["Acme Services Ltd"], "Acme Services Holdings Ltd")
    assert names_company("sales at Old Name Trading fell", [SUB, "OLD NAME TRADING LTD"], None)


# --- what is believed about the filing --------------------------------------------------------


def test_a_parent_name_or_number_not_in_the_text_is_left_out():
    (d,) = check(record(), parent_name="Someone Else plc", parent_number="99999999",
                 currency="EUR").drivers
    assert (d.parent_name, d.parent_number, d.currency) == (None, None, None)


def test_the_groups_own_earlier_year_end_is_used_only_if_printed():
    later = date(2025, 12, 31)  # the subsidiary's year; the group's ended the March before
    result = check(record(), filed_for=later)
    assert result.year_end == YEAR and result.drivers[0].filing_period_end == later
    assert check(record(), filed_for=later, accounts_year_end="2025-06-30").year_end == later


def test_reasons_that_fail_the_quote_checks_are_dropped():
    result = check(record(quote="Sales doubled because we hired many more people"))
    assert result.drivers == [] and "isn't in the accounts" in result.dropped[0]


# --- the company's own figures ----------------------------------------------------------------


def test_the_companys_own_direction_is_noted_but_its_figures_are_not_touched():
    periods = [own(2025, 4e6), own(2024, 5e6)]
    before = [p.model_dump() for p in periods]
    (d,) = check(record(), periods=periods).drivers
    assert (d.direction, d.own_direction) == ("up", "down")
    assert [p.model_dump() for p in periods] == before


def test_an_unverified_or_differently_named_figure_is_not_compared():
    periods = [own(2025, 4e6, unverified=["turnover"]), own(2024, 5e6)]
    (d,) = check(record(), periods=periods).drivers
    assert d.own_direction is None
    (d,) = check(record(measure="Europe turnover"), periods=[own(2025, 4e6), own(2024, 5e6)]).drivers
    assert d.own_direction is None


# --- through the lookup -----------------------------------------------------------------------


class FakeClaude:
    calls = 0

    def __call__(self, system, user, schema):
        self.calls += 1
        assert schema is ParentExtraction and f"Subsidiary: {SUB}" in user
        return Completion(extraction(record(), europe(membership_quote=MEMBER)), "claude_code/test")


class FakeClient:
    def __init__(self, key):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def document_content(self, *args, **kwargs):
        return b"%PDF"


def profile_with_parent_accounts(years=(2025,)) -> CompanyProfile:
    held = []
    for year in years:
        p = ParentAccounts(period_end=date(year, 3, 31), document_url=f"{URL}?{year}")
        p._meta_url = f"https://example.test/meta/{year}"
        held.append(p)
    return CompanyProfile(query="x", identity=Identity(name=SUB, company_number="00000001"),
                          financials=Financials(parent_accounts=held,
                                                periods=[own(2025, 4e6), own(2024, 5e6)]))


def fake_lookup(monkeypatch, tmp_path) -> FakeClaude:
    claude = FakeClaude()
    monkeypatch.delenv("INFORMANT_REASONS", raising=False)
    monkeypatch.setattr(pipeline, "make_complete", lambda cache=None: (claude, "claude_code"))
    monkeypatch.setattr(pipeline, "CompaniesHouseClient", FakeClient)
    monkeypatch.setattr(reasons_source, "narrative_document",
                        lambda data, **kw: ([PdfPage(4, PAGE, ["narrative"])], [], "ocr"))
    return claude


def test_the_parents_reasons_are_stored_apart_cached_and_printed_with_labels(
        monkeypatch, tmp_path, capsys):
    claude = fake_lookup(monkeypatch, tmp_path)
    cache = AccountsCache(tmp_path)
    for _ in range(2):
        profile = profile_with_parent_accounts()
        before = [p.model_dump() for p in profile.financials.periods]
        pipeline.research_parent_reasons(profile, accounts_cache=cache)
    fin = profile.financials
    assert claude.calls == 1
    assert fin.drivers == [] and fin.accounts_read == []
    assert [p.model_dump() for p in fin.periods] == before
    assert [d.scope for d in fin.parent_drivers] == ["group", "segment"]

    _print_registry(CompanyProfile.model_validate_json(profile.to_json()))
    out = " ".join(capsys.readouterr().out.split())
    assert "Why the parent (Acme Holdings Group Limited) says results changed" in out
    assert "figures are the group's, not this company's" in out
    assert 'About the whole group: "turnover" up £80m -> £90m (GBP)' in out
    assert "this company's own figure went down that year" in out
    assert "About the group's Europe part, which includes this company" in out
    assert "Why results changed, in the company's words" not in out


def test_only_the_newest_group_accounts_are_read(monkeypatch, tmp_path):
    claude = fake_lookup(monkeypatch, tmp_path)
    profile = profile_with_parent_accounts(years=(2025, 2024, 2023, 2022))
    pipeline.research_parent_reasons(profile)
    assert claude.calls == pipeline.MAX_PARENT_FILINGS == len(profile.financials.parent_accounts_read)
    assert any("only the newest 3 of 4" in n for n in profile.financials.notes)


def test_nothing_is_asked_without_parent_accounts_or_when_turned_off(monkeypatch, tmp_path):
    claude = fake_lookup(monkeypatch, tmp_path)
    pipeline.research_parent_reasons(profile_with_parent_accounts(years=()))
    monkeypatch.setenv("INFORMANT_REASONS", "off")
    pipeline.research_parent_reasons(profile_with_parent_accounts())
    assert claude.calls == 0
