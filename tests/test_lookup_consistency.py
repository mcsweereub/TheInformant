"""Faults between the stages of a lookup: unchecked figures, bank figures, a parent's report,
contradictory notes and people's names. All companies are invented."""

from datetime import date, datetime

from informant import pipeline
from informant.changes import compare
from informant.llm.accounts import AccountsResult
from informant.llm.insights import build_brief, person_checker
from informant.llm.reasons import ExtractedReason, check_reasons
from informant.schema import (
    Citation,
    Classification,
    CompanyProfile,
    Driver,
    FinancialPeriod,
    Financials,
    Identity,
    Officer,
    People,
    PublicContract,
    PublicContracts,
    SicCode,
)
from informant.sources.accounts_pdf import AccountsDocument, PdfPage, verify_report
from informant.sources.website.research import _merge_llm, is_person

YEAR = date(2025, 3, 31)


def profile(*periods: FinancialPeriod, sic: str = "10710", name: str = "Example Bakery Limited",
            **financials) -> CompanyProfile:
    return CompanyProfile(
        query="x", identity=Identity(name=name, company_number="00000001"),
        classification=Classification(sic_codes=[SicCode(code=sic)]),
        people=People(officers=[Officer(name="BAKER, Jane", role="director")]),
        financials=Financials(periods=list(periods), **financials))


def test_an_unverified_figure_does_not_detach_a_reason():
    quote = "Turnover increased to £12.0m because we opened two new shops."
    record = ExtractedReason(year_end="2025-03-31", measure="turnover", direction="up", to_value="£12.0m",
                             reason="New shops.", cause="company", quote=quote)
    held = FinancialPeriod(period_end=YEAR, turnover=8_000_000, unverified=["turnover"])
    (d,) = check_reasons([record], [(1, quote)], YEAR, "u", [held]).drivers
    assert d.metrics == ["turnover"]


def test_old_pdf_figures_load_marked_unverified():
    p = profile(FinancialPeriod(period_end=YEAR, net_assets=5, method="ocr"),
                FinancialPeriod(period_end=date(2024, 3, 31), net_assets=4, method="ixbrl"))
    p.schema_version = "0.18.0"
    loaded = CompanyProfile.model_validate_json(p.to_json())
    assert [x.unverified for x in loaded.financials.periods] == [["net_assets"], []]
    assert "net_assets GBP 5 (unverified)" in build_brief(loaded)


def test_a_banks_revenue_is_not_attached_to_a_charted_turnover():
    d = Driver(period_end=YEAR, metrics=["turnover"], measure="revenue", direction="up", explanation="x",
               cause="outside", citations=[Citation(source="u", quote="q")])
    assert profile(sic="64191", drivers=[d]).financials.drivers[0].metrics == []
    assert profile(drivers=[d.model_copy(update={"metrics": ["turnover"]})]).financials.drivers[0].metrics


def test_the_no_turnover_note_goes_once_a_turnover_is_read():
    note = "no turnover figure: small companies needn't file a profit and loss account"
    assert profile(FinancialPeriod(period_end=YEAR), notes=[note]).financials.notes == [note]
    assert profile(FinancialPeriod(period_end=YEAR, turnover=1), notes=[note]).financials.notes == []


def test_the_model_reading_replaces_the_note_that_the_rules_found_nothing(monkeypatch):
    doc = AccountsDocument("ocr", "u", YEAR, None, 1, [PdfPage(1, "x", [])], [], None)
    seen = {}

    def get_document(*a, **k):
        seen.update(k)
        return doc

    monkeypatch.setattr(pipeline, "get_accounts_document", get_document)
    monkeypatch.setattr(pipeline, "make_complete", lambda cache=None: (None, "claude_code"))
    monkeypatch.setattr(pipeline, "extract_accounts", lambda *a, **k: AccountsResult(
        periods=[{"period_end": "2025-03-31", "turnover": 5.0}],
        shareholders=[("Jane Baker", "60%"), ("Jane Baker Holdings Ltd", "40%")]))
    monkeypatch.setenv("COMPANIES_HOUSE_API_KEY", "test-key")
    p = profile(latest_filing_format="pdf", notes=[pipeline.NO_SCAN_FIGURES])
    pipeline.research_pdf_accounts(p, use_web=False)
    assert pipeline.NO_SCAN_FIGURES not in p.financials.notes
    assert [s.name for s in p.funding.shareholders] == ["Jane Baker Holdings Ltd"]
    assert seen["owned"] is False


def test_a_parents_annual_report_is_not_taken_for_the_subsidiarys():
    name = "Widget Depots Limited"
    group = ["Widget Group plc annual report", "Highlights", "Review", "x", "y",
             "Subsidiaries: Widget Depots Limited. Year ended 31 March 2025"]
    own = ["Widget Depots Ltd\nAnnual report for the year ended 31 March 2025"]
    assert verify_report(group, name, YEAR)  # nothing to suspect without a parent
    assert not verify_report(group, name, YEAR, owned=True)
    assert verify_report(own, name, YEAR, owned=True)


def test_the_companys_own_name_is_not_a_person():
    person = person_checker(profile(name="Jane Baker Limited"))
    assert not person("Jane Baker Limited opened a shop")
    assert person("The director Jane Baker opened a shop")
    assert is_person("Jane Baker", person) and not is_person("Jane Baker Family Trust", person)


def test_website_history_facts_and_owners_name_no_one():
    from informant.llm.prompts import WebsiteExtraction
    from informant.llm.result import ExtractionResult

    p = profile()
    data = WebsiteExtraction.model_validate({
        "summary": "A bakery.", "business_model": "B2C", "target_markets": [], "sectors": [], "tags": [],
        "products": [], "customers": [], "offices": [], "findings": [], "measures": [], "unclear": [],
        "milestones": [{"year": "1990", "event": "Jane Baker joined.", "source_page": ""},
                       {"year": "1991", "event": "The first shop opened.", "source_page": ""}],
        "key_facts": ["Run by Jane Baker.", "Bakes daily."],
        "funding_rounds": [{"year": "2000", "round": "seed", "amount": "", "source_page": "",
                            "investors": ["Jane Baker", "Example Capital"]}],
        "shareholders": [{"name": "Jane Baker", "stake": "", "source_page": ""}],
    })
    _merge_llm(p, ExtractionResult(data=data, model="t"), [])
    assert [m.event for m in p.history] == ["The first shop opened."]
    assert [k.text for k in p.key_facts] == ["Bakes daily."]
    assert p.funding.rounds[0].investors == ["Example Capital"] and p.funding.shareholders == []


def test_an_award_seen_before_under_either_source_is_not_new():
    def looked(**award) -> CompanyProfile:
        p = profile()
        p.generated_at = datetime(2026, 1, 1)
        p.public_contracts = PublicContracts(searched_for="Example",
                                             items=[PublicContract(title="Bread", **award)])
        return p

    both = looked(url="https://example.test/cf", reference="a/1")
    for before in (looked(url="https://example.test/fts", reference="a/1"),
                   looked(url="https://example.test/cf")):
        assert not [c for c in compare(before, both).changes if c.section == "public_contracts"]
    new = looked(url="https://example.test/other", reference="b/1")
    assert [c.kind for c in compare(both, new).changes if c.section == "public_contracts"] == ["added"]
