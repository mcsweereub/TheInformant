"""Banks and insurers get their own figures, never turnover or cash. An ordinary company
is unchanged. No real OCR or model calls."""

from datetime import date

import pytest

from informant.changes import compare
from informant.cli.common import out
from informant.cli.render import _print_registry
from informant.llm.accounts import FactsExtraction, extract_accounts
from informant.llm.backends.base import Completion
from informant.llm.insights import build_brief
from informant.schema import (
    Classification,
    CompanyProfile,
    FinancialPeriod,
    Financials,
    Identity,
    SicCode,
    Source,
)
from informant.sectors import sector_of
from informant.sources import scan_backfill
from informant.sources.accounts_pdf import PdfPage
from informant.sources.scan_backfill import Filing, backfill
from informant.sources.scan_ocr import choose
from informant.sources.scan_table import Row, Table, figures_from, pick
from informant.storage import index_entry

BANK, INSURER, ORDINARY = "64191", "65120", "41201"


def profile(sic: str, *periods: FinancialPeriod, notes=()) -> CompanyProfile:
    return CompanyProfile(
        query="01234567", identity=Identity(name="X LIMITED", company_number="01234567"),
        classification=Classification(sic_codes=[SicCode(code=sic)]),
        financials=Financials(sources=[Source(name="companies_house")], periods=list(periods),
                              notes=list(notes)))


def period(year=2025, **figures) -> FinancialPeriod:
    return FinancialPeriod(period_end=date(year, 12, 31), **figures)


def test_sector_comes_from_the_sic_code():
    assert sector_of([BANK]) == "bank"
    assert all(sector_of([c]) == "insurer" for c in ("65110", "65120", "65201", "65202"))
    assert sector_of([ORDINARY]) is None and sector_of(["66220"]) is None  # brokers have turnover


# --- saved data ---------------------------------------------------------------------------


def test_old_saved_profiles_load_without_turnover_or_cash():
    old = profile(ORDINARY, period(turnover=9, cash=3, net_assets=5, unverified=["cash"]))
    saved = old.model_dump(mode="json")
    saved["schema_version"] = "0.20.0"
    saved["classification"]["sic_codes"][0]["code"] = BANK
    for name in ("total_income", "customer_deposits", "insurance_revenue", "gross_written_premiums"):
        del saved["financials"]["periods"][0][name]  # didn't exist then
    loaded = CompanyProfile.model_validate(saved)
    p = loaded.financials.periods[0]
    assert (p.turnover, p.cash, p.net_assets, p.unverified) == (None, None, 5, [])
    assert p.total_income is None  # an old "turnover" may have been gross revenue: not reused


def test_an_ordinary_company_keeps_turnover_and_cash():
    p = profile(ORDINARY, period(turnover=9, cash=3, total_income=7)).financials.periods[0]
    assert (p.turnover, p.cash, p.total_income) == (9, 3, None)


def test_total_equity_falls_back_to_the_equity_tag():
    assert profile(BANK, period(equity=4)).financials.periods[0].net_assets == 4
    assert profile(ORDINARY, period(equity=4)).financials.periods[0].net_assets is None


def test_a_calculated_equity_stays_marked_when_shown_as_total_equity():
    p = profile(BANK, period(equity=4, calculated=["equity"]))
    assert p.financials.periods[0].calculated == ["equity", "net_assets"]
    again = type(p).model_validate(p.model_dump())
    assert again.financials.periods[0].calculated == ["equity", "net_assets"]


def test_from_pages_follows_the_figures_a_sector_copies_and_drops():
    p = profile(BANK, period(equity=4, cash=1, from_pages=["equity", "cash"])).financials.periods[0]
    assert p.from_pages == ["equity", "net_assets"]


# --- displays -----------------------------------------------------------------------------


def table_text(p: CompanyProfile) -> str:
    out.width, width = 200, out.width
    try:
        with out.capture() as captured:
            _print_registry(p)
    finally:
        out.width = width
    return captured.get()


def test_bank_displays():
    p = profile(BANK, period(total_income=2_000_000, profit_before_tax=500_000, net_assets=9_000_000,
                             customer_deposits=16_000_000, turnover=3_000_000, cash=1_000_000),
                notes=["no turnover figure: small companies needn't file a profit and loss account"])
    text = table_text(p)
    for label in ("Total income", "Profit before tax", "Total equity", "Customer deposits"):
        assert label in text
    assert "Turnover" not in text and "Cash" not in text and "turnover" not in text
    brief = build_brief(p)
    assert "total_income GBP 2" in brief and "customer_deposits" in brief and "turnover GBP" not in brief
    entry = index_entry(p, "x.json")
    assert entry["turnover"] is None and entry["total_income"] == 2_000_000 and entry["sector"] == "bank"


def test_insurer_displays_label_which_top_line():
    p = profile(INSURER, period(2025, insurance_revenue=5_000_000, profit_before_tax=1_000_000),
                period(2022, gross_written_premiums=4_000_000))
    text = table_text(p)
    assert "Insurance revenue" in text and "Gross premiums written" in text
    assert "Turnover" not in text and "Cash" not in text and "Customer" not in text
    only_premiums = table_text(profile(INSURER, period(gross_written_premiums=4_000_000)))
    assert "Gross premiums written" in only_premiums and "Insurance revenue" not in only_premiums
    assert "never compare one with the other" in build_brief(p)


def test_ordinary_company_display():
    text = table_text(profile(ORDINARY, period(turnover=9_000, cash=1_000)))
    assert "Turnover" in text and "Cash" in text and "Total income" not in text


def test_restatements_use_the_sectors_own_figures():
    old = profile(BANK, period(total_income=1_000))
    new = profile(BANK, period(total_income=2_000), period(2024, profit_before_tax=5))
    summaries = [c.summary for c in compare(old, new).changes if c.section == "financials"]
    assert any("total income restated" in s for s in summaries)
    assert any("profit before tax £5" in s and "turnover" not in s for s in summaries)


# --- the LLM reader -----------------------------------------------------------------------


BANK_PAGE = """Consolidated income statement
                                   2025      2024
                                   £m        £m
Revenue                         1,700.5   1,200.4
Interest expense                (400.0)   (300.0)
Total income                    1,300.5     900.4
Profit before tax                  60.5      15.4
Customer deposits              16,600.0  11,200.0
Total equity                    1,400.0   1,100.0
"""


def read(sector, page, **figures):
    asked = {}

    def complete(system, user, schema):
        if schema is FactsExtraction:
            return Completion(None, "test", ["skipped"])
        asked["prompt"], asked["fields"] = system, set(schema.model_json_schema()["$defs"].popitem()[1]["properties"])
        year = dict.fromkeys(asked["fields"], "") | {"period_end": "31 December 2025", "currency": "GBP",
                                                     "unit": "millions"} | figures
        return Completion(schema(years=[year]), "test")

    result = extract_accounts("X", [PdfPage(1, page, ["income_statement"])], date(2025, 12, 31),
                              complete, sector=sector)
    return result.periods[0], asked


def test_llm_asks_a_bank_for_total_income_not_revenue():
    got, asked = read("bank", BANK_PAGE, total_income="1,300.5", profit_before_tax="60.5",
                      net_assets="1,400.0", customer_deposits="16,600.0")
    assert got["total_income"] == 1_300_500_000 and got["customer_deposits"] == 16_600_000_000
    assert not {"turnover", "cash", "gross_profit"} & asked["fields"]
    assert 'Never use "revenue"' in asked["prompt"] and "adjusted" in asked["prompt"]


def test_llm_keeps_an_insurers_two_top_lines_apart():
    page = "Insurance revenue 3,100.0\nGross premiums written 3,400.0\nProfit before tax 210.0"
    got, asked = read("insurer", page, insurance_revenue="3,100.0", gross_written_premiums="3,400.0",
                      profit_before_tax="210.0")
    assert (got["insurance_revenue"], got["gross_written_premiums"]) == (3_100_000_000, 3_400_000_000)
    assert not {"turnover", "cash", "total_income", "customer_deposits"} & asked["fields"]


def test_llm_asks_an_insurer_for_the_shareholders_profit_before_tax():
    _, asked = read("insurer", "Profit before tax 210.0", profit_before_tax="210.0")
    assert "take the shareholders' line" in asked["prompt"]
    assert '"profit before tax attributable to shareholders\' returns"' in asked["prompt"]
    assert "Never take the line that includes policyholders' tax" in asked["prompt"]


def test_llm_asks_an_ordinary_company_for_turnover():
    got, asked = read(None, "Revenue 2,148.7", turnover="2,148.7")
    assert got["turnover"] == 2_148_700_000 and "total_income" not in asked["fields"]


# --- the scanned-accounts reader ----------------------------------------------------------


def table(*rows: tuple[str, float, float]) -> Table:
    return Table([(1500.0, "cur"), (1800.0, "prior")], "millions",
                 [Row(label, {0: (a, 1, str(a)), 1: (b, 1, str(b))}, 100.0 + 40 * i)
                  for i, (label, a, b) in enumerate(rows)], 50.0)


def scanned(monkeypatch, sector, pl: Table, bs: Table) -> dict:
    monkeypatch.setattr(scan_backfill, "ScanPdf", lambda data: None)
    monkeypatch.setattr(scan_backfill, "find_pages", lambda pdf, workers, sector, group: {"pl": [0], "bs": [1]})
    monkeypatch.setattr(scan_backfill, "_table",
                        lambda pdf, number, engine, wanted: ((pl, bs)[number], []))
    monkeypatch.setattr(scan_backfill, "rapid_available", lambda: False)
    periods, _ = backfill([Filing(date(2025, 12, 31), None, "u", "m", lambda: b"")], sector=sector)
    return periods[0]


BANK_PL = table(("Revenue", 1700.5, 1200.4), ("Interest expense", -400.0, -300.0),
                ("Total income", 1300.5, 900.4), ("Underlying profit before tax", 113.9, 80.0),
                ("Profit before tax", 60.5, 15.4))
BALANCE_SHEET = table(("Cash and balances at central banks", 9000.0, 8000.0),
                      ("Deposits from banks", 50.0, 40.0), ("Customer deposits", 16600.0, 11200.0),
                      ("Total equity", 1400.0, 1100.0))


def test_scanned_bank_takes_total_income_over_revenue(monkeypatch):
    got = scanned(monkeypatch, "bank", BANK_PL, BALANCE_SHEET)
    assert got["total_income"] == 1_300_500_000
    assert got["profit_before_tax"] == 60_500_000  # statutory, not underlying
    assert got["customer_deposits"] == 16_600_000_000 and got["net_assets"] == 1_400_000_000
    assert "turnover" not in got and "cash" not in got


def test_scanned_insurer_keeps_premiums_and_revenue_apart(monkeypatch):
    pl = table(("Gross premiums written", 3400.0, 3000.0), ("Insurance revenue", 3100.0, 2800.0),
               ("Profit before tax", 210.0, 190.0))
    got = scanned(monkeypatch, "insurer", pl, BALANCE_SHEET)
    assert got["insurance_revenue"] == 3_100_000_000 and got["gross_written_premiums"] == 3_400_000_000
    assert not {"turnover", "cash", "total_income", "customer_deposits"} & got.keys()


def test_scanned_ordinary_company_is_unchanged(monkeypatch):
    got = scanned(monkeypatch, None, BANK_PL, BALANCE_SHEET)
    assert got["turnover"] == 1_700_500_000 and got["cash"] == 9_000_000_000
    assert "total_income" not in got and "customer_deposits" not in got


def test_net_operating_income_counts_only_above_impairment():
    above = table(("Net operating income", 10.0, 9.0), ("Impairment losses", -1.0, -1.0))
    below = table(("Impairment losses", -1.0, -1.0), ("Net operating income", 9.0, 8.0))
    assert pick(above, "total_income") and not pick(below, "total_income")


def test_a_statutory_insurers_account_is_found_as_the_profit_and_loss_page():
    rows = "\n".join(f"row {n},000" for n in range(100, 120))
    account = f"Profit and loss account\nEarned premiums\n{rows}\nProfit before tax 1,000"
    other = f"Profit and loss account\n{rows}\nrow 1,000\nrow 2,000\nrow 3,000"
    assert choose([other, account], "insurer")["pl"][0] == 1


# --- real labels from bank and insurer statements (figures in millions) -------------------

# Prudential 2025, US$m. 5,121 includes the tax paid for policyholders.
BOTH = "Profit before tax (being tax attributable to shareholders' and policyholders' returns)"
SHAREHOLDERS = "Profit before tax attributable to shareholders' returns"
PRUDENTIAL = (
    (BOTH, 5121, 3300),
    ("Tax charge attributable to policyholders' returns", -180, -347),
    (SHAREHOLDERS, 4941, 2953),
    ("Total tax charge attributable to shareholders' and policyholders' returns", -1002, -885),
    ("Remove tax charge attributable to policyholders' returns", 180, 347),
    ("Tax charge attributable to shareholders' returns", -822, -538),
    ("Profit for the year", 4119, 2415),
)


def labels(figure: str, *rows: str) -> list[str]:
    return [r.label for r in pick(table(*((label, 2.0, 1.0) for label in rows)), figure)]


@pytest.mark.parametrize("apostrophe", ["'", "\u2019", ""])
def test_life_insurer_takes_the_shareholders_profit_and_verifies_it(apostrophe):
    pl = table(*((label.replace("'", apostrophe), a, b) for label, a, b in PRUDENTIAL))
    figures = figures_from({"pl": pl})
    for year, value in (("cur", 4941), ("prior", 2953)):
        pbt = figures[("profit_before_tax", year)]
        assert pbt.value == value * 1_000_000
        assert "PBT + tax = PAT" in pbt.checks


def test_policyholder_line_is_never_taken_even_alone():
    # If the shareholders' line is unreadable, no figure is better than the wrong one.
    assert labels("profit_before_tax", BOTH) == []


def test_shareholders_line_wins_when_the_other_label_is_wrapped():
    first = "Profit before tax (being tax attributable to shareholders' and"
    assert labels("profit_before_tax", first, SHAREHOLDERS)[0] == SHAREHOLDERS


def test_natwest_operating_profit_before_tax_is_the_statutory_line():
    pl = table(("Total income", 16641, 14703), ("Profit before impairment losses", 8300, 6500),
               ("Impairment losses", -592, -305), ("Operating profit before tax", 7708, 6195))
    assert [r.label for r in pick(pl, "profit_before_tax")] == ["Operating profit before tax"]
    assert not pick(pl, "operating_profit")
    assert figures_from({"pl": pl})[("profit_before_tax", "cur")].value == 7_708_000_000


def test_a_plain_profit_before_tax_line_beats_the_operating_one():
    got = labels("profit_before_tax", "Operating profit before tax", "Profit before tax")
    assert got[0] == "Profit before tax"


@pytest.mark.parametrize("label", [
    "Profit before impairment losses", "Underlying operating profit before tax",
    "Adjusted operating profit before tax", "Operating profit before tax and exceptional items",
    "Adjusted profit before tax attributable to shareholders' returns",
])
def test_not_a_statutory_profit_before_tax(label):
    assert labels("profit_before_tax", label) == []


@pytest.mark.parametrize("label", [
    "Profit or loss on ordinary activities before tax",  # SI 2008/410
    "Profit on ordinary activities before tax", "Profit/(loss) before tax",
    "(Loss)/profit before taxation", "Profit before tax from continuing operations",
])
def test_profit_before_tax_wordings(label):
    assert labels("profit_before_tax", label) == [label]


@pytest.mark.parametrize("label", [
    "Deposits at amortised cost from customers",  # Barclays Bank
    "Deposits by customers", "Deposits from customers", "Customer deposits", "Customer accounts",
])
def test_customer_deposit_wordings(label):
    assert labels("customer_deposits", label) == [label]


def test_barclays_takes_deposits_from_customers_not_banks():
    bs = table(("Deposits at amortised cost from banks", 14000, 13000),
               ("Deposits at amortised cost from customers", 324358, 306124))
    assert figures_from({"bs": bs})[("customer_deposits", "cur")].value == 324_358_000_000
    assert labels("customer_deposits", "Deposits by banks", "Deposits from banks") == []


def test_bank_prompt_names_the_deposit_wordings():
    _, asked = read("bank", BANK_PAGE, total_income="1,300.5", profit_before_tax="60.5")
    assert '"deposits by customers"' in asked["prompt"]
    assert '"deposits at amortised cost from customers"' in asked["prompt"]
