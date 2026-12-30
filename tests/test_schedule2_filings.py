"""Faults found reading C. Hoare & Co, Weatherbys and Cambridge & Counties scans. Row labels
and layouts are as on the filings."""

from informant.sources.scan_ocr import TOPICS, Word, choose, heading
from informant.sources.scan_table import Row, Table, figures_from, parse_table, pick


def _words(*lines: tuple) -> list[Word]:
    """(label, {x of right edge: figure}) per line."""
    out = []
    for n, (label, figures) in enumerate(lines):
        y, x = 100 + 40 * n, 50
        for text in label.split():
            out.append(Word(text, x, y, x + 8 * len(text), y + 20))
            x += 8 * len(text) + 8
        for right, figure in figures.items():
            out.append(Word(figure, right - 8 * len(figure), y, right, y + 20))
    return out


HEAD = ("", {700: "2025", 850: "2024"})


def test_a_wrapped_profit_before_tax_label_is_joined():
    table = parse_table(_words(
        HEAD,
        ("Operating profit, being profit", {}),
        ("before exceptional items and", {}),
        ("taxation", {700: "12,836", 850: "26,704"}),
        ("Exceptional item", {700: "10,238", 850: "(2,128)"}),
        ("Operating profit, being profit", {}),
        ("before taxation", {700: "23,074", 850: "24,576"}),
    ), 1000, 1400)
    assert [r.values[0][0] for r in pick(table, "profit_before_tax")] == [23074]


def test_a_section_heading_is_not_glued_to_the_row_under_it():
    table = parse_table(_words(HEAD, ("Turnover", {}), ("continuing operations", {700: "500", 850: "400"})),
                        1000, 1400)
    assert table.rows[-1].label == "continuing operations"


def test_customers_accounts_with_an_apostrophe():
    table = Table([(500.0, "cur")], "thousands", [Row("Customers’ accounts", {0: (9.0, 0, "9")}, 1.0)], 0.0)
    assert pick(table, "customer_deposits")


def _weatherbys(equity: float = 111114) -> Table:
    """Parts of equity in the year's left column, its unlabelled total in the right one."""
    rows = [("Total assets", {1: 2053447}), ("Customer accounts", {1: 1905431}),
            ("Other liabilities", {1: 36902}), ("Total liabilities", {1: 1942333}),
            ("SHAREHOLDER'S FUNDS", {}), ("Called up share capital", {0: 7000}),
            ("Contingent convertible securities", {0: 3000}), ("Revaluation reserve", {0: 231}),
            ("Profit and loss account", {0: 100883}), ("", {1: equity}),
            ("Total liabilities and equity", {1: 2053447})]
    return Table([(500.0, "cur"), (600.0, "cur")], "thousands",
                 [Row(label, {c: (float(v), 0, f"{v:,}") for c, v in values.items()}, float(y))
                  for y, (label, values) in enumerate(rows)], -1.0, unit_stated=True)


def test_an_equity_total_printed_without_a_label():
    figure = figures_from({"bs": _weatherbys()})[("net_assets", "cur")]
    assert figure.value == 111_114_000 and figure.calculated and not figure.failed


def test_an_unlabelled_total_that_does_not_add_up_is_not_used():
    assert ("net_assets", "cur") not in figures_from({"bs": _weatherbys(111_141)})


def test_a_balance_sheet_heading_on_the_same_line_as_the_running_header():
    line = "CONSOLIDATED AND COMPANY BALANCE SHEETS C. HOARE & CO. ANNUAL REPORT 2026"
    assert heading(line, TOPICS["bs"])
    body = "\n".join([line, *("Total equity 604,683 558,231 603,668 557,963" for _ in range(4))])
    assert choose([body], "bank")["bs"] == [0]
    assert not heading("The maximum exposure to credit risk is shown by the carrying amounts in the balance sheet",
                       TOPICS["bs"])


def test_the_income_sum_skips_a_total_of_expenses():
    # C. Hoare & Co 2025 without its printed "Total income"
    rows = (("Interest receivable", 397149), ("Interest payable", -182502), ("Net interest income", 214647),
            ("Dividend income", 9621), ("Other finance income", 1), ("Fees and commissions receivable", 10858),
            ("Fees and commissions payable", -1227), ("Net fees and commissions income", 9631),
            ("Dealing profits", 8778), ("Other operating income", 6723),
            ("Administrative expenses including staff costs", -172087), ("Amortisation", -8608),
            ("Depreciation", -2750), ("Total operating expenses", -183445),
            ("Impairment charge on loans and advances", -2222), ("Profit before taxation", 63734))
    table = Table([(500.0, "cur")], "thousands",
                  [Row(label, {0: (float(v), 0, f"{v:,}")}, float(y)) for y, (label, v) in enumerate(rows)],
                  -1.0, unit_stated=True)
    assert figures_from({"pl": table})[("total_income", "cur")].value == 249_401_000
