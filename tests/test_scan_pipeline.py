"""The scanned-accounts reader as part of a lookup: which filings it reads, how its figures
merge with others, and what is allowed to act on an unverified figure. No OCR here."""

import sys
from contextlib import nullcontext
from datetime import date, datetime
from types import SimpleNamespace

import pytest
import respx
from PIL import Image
from test_registry_details import DOC, FakeRegistry, N, accounts_item

from informant import pipeline
from informant.changes import compare
from informant.llm.insights import build_brief
from informant.schema import (
    Classification,
    CompanyProfile,
    FinancialPeriod,
    Financials,
    Identity,
    ScannedFiling,
    SicCode,
    Source,
)
from informant.sources import scan_backfill, scan_ocr
from informant.sources.companies_house import CompaniesHouseClient
from informant.sources.companies_house.accounts import fetch_financials, merge_period
from informant.sources.companies_house.risk import compute_risk
from informant.sources.scan_backfill import Filing, backfill


def period(year: int, unverified=(), **figures) -> FinancialPeriod:
    return FinancialPeriod(period_end=date(year, 12, 31), unverified=list(unverified), **figures)


def profile(*periods: FinancialPeriod, sic: str = "41201", version: str | None = None) -> CompanyProfile:
    p = CompanyProfile(
        query=N, identity=Identity(name="BIG CO LIMITED", company_number=N, status="active"),
        classification=Classification(sic_codes=[SicCode(code=sic)]),
        financials=Financials(sources=[Source(name="companies_house")], periods=list(periods)))
    if version:
        p.schema_version = version
    return p


# --- which filings ------------------------------------------------------------------------


@respx.mock
def test_scanned_filings_are_listed_once_per_year_end_and_amended_wins():
    amended = accounts_item("2024-12-31", "2025-11-01", "amended")
    amended["description"] = "accounts-amended-with-accounts-type-full"
    fake = FakeRegistry(accounts=[amended, accounts_item("2024-12-31", "2025-06-01", "original"),
                                  accounts_item("2023-12-31", "2024-06-01", "older")])
    fake.pdf_document("amended")
    fake.pdf_document("older")
    with CompaniesHouseClient("k") as ch:
        fin = fetch_financials(ch, N)
    assert [(str(f.made_up), f.meta_url) for f in fin._scanned] == [
        ("2024-12-31", f"{DOC}/amended"), ("2023-12-31", f"{DOC}/older")]


# --- merging ------------------------------------------------------------------------------


def test_merge_fills_gaps_and_never_replaces_exact_figures():
    periods = [period(2024, net_assets=100)]
    merge_period(periods, FinancialPeriod(period_end=date(2024, 12, 28), net_assets=999, cash=5,
                                          unverified=["cash"]))
    assert len(periods) == 1  # 52/53-week dates are the same year
    assert (periods[0].net_assets, periods[0].cash, periods[0].unverified) == (100, 5, ["cash"])


def test_merge_verified_replaces_unverified_and_a_better_source_can():
    periods = [period(2024, ["cash", "turnover"], cash=1, turnover=1)]
    merge_period(periods, period(2024, cash=2))
    assert periods[0].cash == 2 and periods[0].unverified == ["turnover"]
    merge_period(periods, period(2024, ["turnover"], turnover=3))
    assert periods[0].turnover == 1  # another unchecked reading is no better
    merge_period(periods, period(2024, ["turnover"], turnover=3), replace_unverified=True)
    assert periods[0].turnover == 3 and periods[0].unverified == ["turnover"]


def test_merge_records_which_figures_of_a_tagged_year_came_from_pages():
    periods = [period(2024, net_assets=100, method="ixbrl")]
    merge_period(periods, period(2024, ["turnover"], net_assets=999, cash=1, turnover=1, method="ocr"))
    assert periods[0].method == "ixbrl"
    assert periods[0].from_pages == ["turnover", "cash"]  # net_assets kept its tagged value
    merge_period(periods, period(2024, turnover=2, method="annual_report"))
    assert periods[0].from_pages == ["cash", "turnover"]  # replaced by another page reading
    merge_period(periods, period(2024, turnover=3, method="ixbrl"), replace_unverified=True)
    assert periods[0].from_pages == ["cash", "turnover"]  # a verified figure isn't replaced


def test_a_tagged_figure_replacing_a_page_figure_is_no_longer_from_pages():
    periods: list[FinancialPeriod] = []
    merge_period(periods, period(2024, ["cash"], cash=1, net_assets=5, method="ocr"))
    assert periods[0].from_pages == ["cash", "net_assets"]  # a new year is recorded too
    merge_period(periods, period(2024, cash=2, method="ixbrl"))
    assert periods[0].cash == 2 and periods[0].from_pages == ["net_assets"]


@pytest.mark.parametrize("method, expected", [("ixbrl", ["cash"]),
                                              ("ocr", ["cash", "net_assets"])])
def test_profiles_saved_before_from_pages_still_load(method, expected):
    saved = profile(period(2024, ["cash"], cash=1, net_assets=5, method=method)).model_dump(mode="json")
    saved["schema_version"] = "0.25.0"
    del saved["financials"]["periods"][0]["from_pages"]
    loaded = CompanyProfile.model_validate(saved)
    loaded.drop_inapplicable_figures()  # running again adds nothing twice
    assert loaded.financials.periods[0].from_pages == expected


def test_merge_never_mixes_currencies():
    periods = [period(2024, net_assets=100)]
    assert not merge_period(periods, period(2024, cash=5, currency="EUR"))
    assert periods[0].cash is None


# --- the pipeline step -----------------------------------------------------------------------


def test_scan_step_merges_figures_and_skips_turnover_for_banks(monkeypatch):
    seen = {}

    def fake_backfill(filings, *, cache=None, progress=None, sector=None):
        seen["sector"] = sector
        return ([{"period_end": "2023-12-31", "currency": "GBP", "net_assets": 7.0, "source_url": "u",
                  "filed_on": "2024-05-01", "unverified": ["net_assets"], "notes": ["a note"],
                  "pages": [3]}], [])

    monkeypatch.setattr(pipeline, "backfill", fake_backfill)
    monkeypatch.setattr(pipeline, "tesseract_path", lambda: "tesseract")
    monkeypatch.setenv("COMPANIES_HOUSE_API_KEY", "k")
    p = profile(period(2024, net_assets=9), sic="64191")
    p.financials.notes = ["Accounts made up to 2023-12-31 were filed as a PDF only"]
    p.financials._scanned = [ScannedFiling(date(2023, 12, 31), "2024-05-01", "u", f"{DOC}/a")]

    assert pipeline.research_scanned_accounts(p)
    assert seen["sector"] == "bank"
    assert [(str(x.period_end), x.net_assets, x.method) for x in p.financials.periods] == [
        ("2024-12-31", 9, None), ("2023-12-31", 7.0, "ocr")]
    assert not any("PDF only" in n for n in p.financials.notes) and "a note" in p.financials.notes


def test_scan_step_without_tesseract_says_so(monkeypatch):
    monkeypatch.setattr(pipeline, "tesseract_path", lambda: None)
    p = profile()
    p.financials._scanned = [ScannedFiling(date(2023, 12, 31), None, "u", f"{DOC}/a")]
    assert not pipeline.research_scanned_accounts(p)
    assert "Tesseract" in p.financials.notes[0]


# --- reading all the filings ---------------------------------------------------------------


def test_backfill_survives_a_bad_filing_and_reuses_its_cache(monkeypatch, tmp_path):
    from informant.cache import AccountsCache

    def reading(value):
        return {"value": value, "raw": str(value), "checks": ["x"], "failed": [], "page": 2, "unit_stated": True}

    class Pdf:
        def __init__(self, data):
            self.year = int(data)

    monkeypatch.setattr(scan_backfill, "ScanPdf", Pdf)
    monkeypatch.setattr(scan_backfill, "find_pages", lambda pdf, workers, sector, group: {})
    monkeypatch.setattr(scan_backfill, "read_filing", lambda pdf, pages, engine, sector: {
        "currency": "GBP", "readings": {"net_assets/cur": reading(pdf.year * 1.0),
                                        "net_assets/prior": reading(pdf.year - 1.0)}})
    downloads = []

    def filing(year):
        def load():
            downloads.append(year)
            if year == 2022:
                raise OSError("gone")
            return str(year).encode()
        return Filing(date(year, 12, 31), None, f"u{year}", f"m{year}", load)

    cache = AccountsCache(tmp_path)
    periods, notes = backfill([filing(2024), filing(2023), filing(2022)], cache=cache)
    assert [(p["period_end"], p["net_assets"], p["unverified"]) for p in periods] == [
        ("2024-12-31", 2024.0, []), ("2023-12-31", 2023.0, []), ("2022-12-31", 2022.0, [])]
    assert "2022-12-31" in notes[0]
    downloads.clear()
    backfill([filing(2024), filing(2023)], cache=cache)
    assert downloads == []


@pytest.mark.parametrize("stopped", [False, True])
def test_backfill_releases_the_second_engine(monkeypatch, stopped):
    class Engine:
        boxes = None

        def __call__(self, image):
            return self

    def read(pdf, pages, engine, sector):
        if engine == "rapid":
            scan_ocr.rapid_words(Image.new("L", (10, 10)))
            if stopped:
                raise KeyboardInterrupt  # not caught per filing: the engine must still go
        return {"currency": "GBP", "readings": {}}  # nothing found, so a second reading is wanted

    built = []
    monkeypatch.setitem(sys.modules, "numpy", SimpleNamespace(array=lambda img: img))
    monkeypatch.setitem(sys.modules, "rapidocr",
                        SimpleNamespace(RapidOCR=lambda params: built.append(1) or Engine()))
    monkeypatch.setattr(scan_ocr, "_rapid", None)
    monkeypatch.setattr(scan_backfill, "rapid_available", lambda: True)
    monkeypatch.setattr(scan_backfill, "ScanPdf", lambda data: None)
    monkeypatch.setattr(scan_backfill, "find_pages", lambda pdf, workers, sector, group: {})
    monkeypatch.setattr(scan_backfill, "read_filing", read)
    filings = [Filing(date(y, 12, 31), None, "u", "m", lambda: b"") for y in (2024, 2023)]
    with pytest.raises(KeyboardInterrupt) if stopped else nullcontext():
        backfill(filings)
    assert built == [1]  # one engine served the whole back-fill
    assert scan_ocr._rapid is None


# --- nothing acts on an unverified figure ----------------------------------------------------


def test_risk_ignores_unverified_figures():
    latest = period(2024, ["net_assets", "cash"], net_assets=-5, cash=1)
    before = period(2023, net_assets=1_000_000, cash=500_000)
    assert compute_risk(profile(latest, before)).flags == []
    latest.unverified = []
    codes = {f.code for f in compute_risk(profile(latest, before)).flags}
    assert {"negative_net_assets", "net_assets_fall", "cash_fall"} <= codes


def test_risk_does_not_compare_across_a_missing_year():
    codes = {f.code for f in compute_risk(profile(period(2024, net_assets=10),
                                                  period(2021, net_assets=1000))).flags}
    assert "net_assets_fall" not in codes


def test_changes_ignore_unverified_figures_on_either_side():
    old = profile(period(2024, ["net_assets"], net_assets=1, turnover=10))
    new = profile(period(2024, ["turnover"], net_assets=2, turnover=11),
                  period(2023, ["net_assets"], net_assets=12345))
    old.generated_at = datetime(2026, 1, 1)
    summaries = [c.summary for c in compare(old, new).changes if c.section == "financials"]
    assert len(summaries) == 1 and "2023-12-31" in summaries[0] and "12" not in summaries[0].split("net assets")[1]


def test_changes_distrust_pdf_figures_saved_before_they_were_marked():
    saved = profile(period(2024, net_assets=1, method="ocr"), version="0.18.0")
    old = CompanyProfile.model_validate_json(saved.to_json())  # marked as it is loaded
    assert old.financials.periods[0].unverified == ["net_assets"]
    new = profile(period(2024, net_assets=2, method="ocr"))
    assert not [c for c in compare(old, new).changes if c.section == "financials"]


def test_insights_brief_marks_unverified_figures():
    brief = build_brief(profile(period(2024, ["net_assets"], net_assets=5, turnover=9)))
    assert "net_assets GBP 5 (unverified)" in brief and "turnover GBP 9," in brief


def test_terminal_table_marks_unverified_figures():
    from informant.cli.common import out
    from informant.cli.render import _print_registry

    with out.capture() as captured:
        _print_registry(profile(period(2024, ["net_assets"], net_assets=5_000, turnover=9_000)))
    text = captured.get()
    assert "£5k?" in text and "£9k?" not in text and "not verified" in text
