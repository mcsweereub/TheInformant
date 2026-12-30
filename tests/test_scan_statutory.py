"""Companies Act bank and insurer formats: no total income line, and "Total liabilities"
that includes equity. Line names from SI 2008/410; the figures are made up."""

from datetime import date

from informant.schema import FinancialPeriod
from informant.sources.companies_house.accounts import merge_period
from informant.sources.scan_backfill import combine, merge_engines
from informant.sources.scan_ocr import choose
from informant.sources.scan_table import Row, Table, figures_from


def _table(*rows: tuple) -> Table:
    """(label, this year, last year); a row may have no values."""
    out = []
    for y, (label, *values) in enumerate(rows):
        out.append(Row(label, {c: (float(v), 0, f"{v:,}") for c, v in enumerate(values)}, float(y)))
    return Table([(500.0, "cur"), (600.0, "prior")], "thousands", out, -1.0, unit_stated=True)


PL = (
    ("Interest receivable",),
    ("Interest receivable and similar income arising from debt securities", 1200, 1000),
    ("Other interest receivable and similar income", 8800, 8000),
    ("Interest payable", -4000, -3500),
    ("Net interest income", 6000, 5500),
    ("Dividend income", 100, 90),
    ("Fees and commissions receivable", 2000, 1800),
    ("Fees and commissions payable", -300, -280),
    ("Dealing profits", 250, 200),
    ("Other operating income", 150, 120),
    ("", 8200, 7430),
    ("Administrative expenses", -5000, -4600),
    ("Depreciation and amortisation", -400, -380),
    ("Provisions for bad and doubtful debts", -600, -500),
    ("Adjustments to provisions for bad and doubtful debts", 50, 40),
    ("Profit on ordinary activities before tax", 2250, 1990),
)

BS = (
    ("Cash and balances at central banks", 5000, 4000),
    ("Loans and advances to customers", 95000, 86000),
    ("Total assets", 100000, 90000),
    ("Liabilities",),
    ("Deposits by banks", 3000, 2000),
    ("Customer accounts", 80000, 73000),
    ("Other liabilities", 1000, 900),
    ("Accruals and deferred income", 500, 400),
    ("Subordinated liabilities", 2000, 2000),
    ("Called up share capital", 4000, 4000),
    ("Share premium account", 1000, 1000),
    ("Reserves",),
    ("(a) Capital redemption reserve", 200, 200),
    ("Profit and loss account", 8300, 6500),
    ("Total liabilities", 100000, 90000),
)


def _value(tables: dict, name: str, slot: str = "cur"):
    figure = figures_from(tables).get((name, slot))
    return None if figure is None else figure.value


def _edit(rows: tuple, label: str, *values) -> tuple:
    return tuple((label, *values) if r[0] == label else r for r in rows)


def test_a_statutory_banks_total_income_is_summed_and_marked_calculated():
    figures = figures_from({"pl": _table(*PL)})
    cur, prior = figures[("total_income", "cur")], figures[("total_income", "prior")]
    assert (cur.value, prior.value) == (8_200_000, 7_430_000)
    assert cur.calculated and cur.checks == ["calculated income less charges = profit before tax"]


def test_charges_printed_without_brackets():
    rows = tuple((r[0], *(abs(v) for v in r[1:])) if "payable" in r[0] or "Administrative" in r[0]
                 or "Depreciation" in r[0] or r[0].startswith("Provisions") else r for r in PL)
    rows = _edit(rows, "Adjustments to provisions for bad and doubtful debts", -50, -40)  # still a write-back
    assert _value({"pl": _table(*rows)}, "total_income") == 8_200_000


def test_no_total_income_unless_the_whole_account_adds_up():
    misread = _edit(PL, "Fees and commissions receivable", 7000, 1800)
    assert _value({"pl": _table(*misread)}, "total_income") is None
    assert _value({"pl": _table(*misread)}, "total_income", "prior") == 7_430_000
    missed = tuple(r for r in PL if r[0] != "Other operating income")
    assert _value({"pl": _table(*missed)}, "total_income") is None
    unknown = _edit(PL, "Dealing profits", 250, 200)
    unknown = tuple(("Sundry items", *r[1:]) if r[0] == "Dealing profits" else r for r in unknown)
    assert _value({"pl": _table(*unknown)}, "total_income") is None


def test_income_printed_below_the_charges_still_counts():
    moved = [r for r in PL if r[0] not in ("Other operating income", "")]
    moved.insert(-1, ("Other operating income", 150, 120))
    assert _value({"pl": _table(*moved)}, "total_income") == 8_200_000


def test_an_ifrs_bank_is_not_summed():
    rows = tuple((r[0].replace("receivable", "income"), *r[1:]) for r in PL)
    assert _value({"pl": _table(*rows)}, "total_income") is None


def test_equity_is_added_up_when_total_liabilities_includes_it():
    figures = figures_from({"bs": _table(*BS)})
    cur, prior = figures[("net_assets", "cur")], figures[("net_assets", "prior")]
    assert (cur.value, prior.value) == (13_500_000, 11_700_000)
    assert cur.calculated and cur.checks and not cur.failed
    assert figures[("customer_deposits", "cur")].value == 80_000_000


def test_capital_first_as_in_the_insurer_format():
    rows = (("Total assets", 900, 800), ("Called up share capital", 100, 100), ("Profit and loss account", 300, 250),
            ("", 400, 350), ("Technical provisions",), ("Provision for unearned premiums", 200, 180),
            ("Claims outstanding", 250, 230), ("Creditors", 50, 40), ("Total liabilities", 900, 800))
    assert _value({"bs": _table(*rows)}, "net_assets") == 400_000


def test_no_equity_unless_certain():
    ifrs = _edit(BS, "Total liabilities", 86500, 78300)
    assert _value({"bs": _table(*ifrs)}, "net_assets") is None
    misread = _edit(BS, "Customer accounts", 86000, 73000)
    assert _value({"bs": _table(*misread)}, "net_assets") is None
    # a reserve under a name we don't know must not be silently left out
    odd = tuple(("Other funds", *r[1:]) if r[0] == "Profit and loss account" else r for r in BS)
    assert _value({"bs": _table(*odd)}, "net_assets") is None


def test_a_printed_equity_total_is_used_as_it_is():
    rows = (*BS[:-1], ("Total capital and reserves", 13500, 11700), BS[-1])
    figure = figures_from({"bs": _table(*rows)})[("net_assets", "cur")]
    assert figure.value == 13_500_000 and not figure.calculated


def test_calculated_figures_stay_labelled_in_the_periods():
    figures = figures_from({"pl": _table(*PL)})
    readings = {f"{n}/{s}": {"value": f.value, "raw": f.raw, "checks": f.checks, "failed": f.failed,
                             "calculated": f.calculated, "unit_stated": f.unit_stated} for (n, s), f in figures.items()}
    periods, _ = combine([{"made_up": date(2025, 12, 31), "filed_on": None, "url": "u",
                           "currency": "GBP", "readings": readings}])
    assert periods[0]["calculated"] == ["total_income"] and periods[0]["unverified"] == []
    merged: list[FinancialPeriod] = [FinancialPeriod(period_end=date(2025, 12, 31), profit_before_tax=1)]
    new = {k: v for k, v in periods[0].items() if k not in ("notes", "pages")}
    merge_period(merged, FinancialPeriod(**new))
    assert merged[0].calculated == ["total_income"]


def test_the_unit_line_read_as_noughts_does_not_stop_the_sums():
    head = ("", 0, 0)  # "£000  £000" under the years, as Tesseract reads it
    assert _value({"pl": _table(head, *PL)}, "total_income") == 8_200_000
    assert _value({"bs": _table(*BS[:3], head, *BS[3:])}, "net_assets") == 13_500_000


def test_a_summary_without_total_equity_comes_after_the_statement_that_prints_it():
    # as in Monzo's 2024 accounts: the five-year summary has more figures but no "Total equity"
    row = "{} 1,234,567 2,345,678 3,456,789 4,567,890 5,678,901"
    summary = "\n".join(["Balance sheet", *(row.format(x) for x in (
        "Loans", "Other assets", "Total assets", "Customer deposits", "Total liabilities"))])
    real = "\n".join(["Statement of financial position", *(f"{x} 1,234,567 2,345,678" for x in (
        "Loans", "Other assets", "Total assets", "Customer deposits", "Total liabilities", "Total equity"))])
    assert choose([summary, real], "bank")["bs"] == [1, 0]
    # with no equity total anywhere, a page with total liabilities still beats one without
    note = summary.replace("Total liabilities", "Other balances")
    assert choose([note, summary], "bank")["bs"] == [1, 0]


def test_a_box_read_as_a_bracket_doesnt_make_a_checked_figure_negative():
    # as in Monzo's 2025 accounts: a dashed box round the column, "902,649" read as "902,649)"
    def reading(value, raw, *checks):
        return {"value": value, "raw": raw, "checks": list(checks), "failed": [], "unsure": False}
    boxed = reading(-902_649_000.0, "902,649)")
    summed = reading(902_649_000.0, "902,649", "rows above sum to it")
    merged = merge_engines({"tess4": boxed, "tess6": boxed, "rapid": summed})
    assert merged["value"] == 902_649_000.0 and merged["checks"] and not merged["failed"]
    # without a check nothing says which sign is right, so it stays unverified
    assert not merge_engines({"tess4": boxed, "rapid": reading(902_649_000.0, "902,649")})["checks"]
    # and engines that differ on the unit are still both doubted
    thousands = reading(902_649.0, "902,649", "rows above sum to it")
    assert merge_engines({"tess4": thousands, "rapid": summed})["failed"]
