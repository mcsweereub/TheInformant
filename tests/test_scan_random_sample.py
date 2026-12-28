"""One small test per reading fault found in a random sample of 70 companies' scanned accounts,
each shaped like the filing that broke."""

import pytest

from informant.sources.scan_ocr import MUST, Word
from informant.sources.scan_table import DASH, parse_table, pick, year_groups
from informant.sources.scan_totals import _heading_words, adjusted_columns


def w(text, x1, y, width=120):
    return Word(text, x1 - width, y, x1, y + 30, 90.0)


def row(label, y, *cells):
    return [w(label, 500, y, 400)] + [w(t, x, y) for t, x in cells]


def test_dates_as_column_headings_keep_this_years_two_subcolumns_together():
    words = [w("31.3.24", 1300, 100), w("31.3.23", 1900, 100)]
    xs = (1100, 1350, 1700, 1950)  # this year inner, outer; last year inner, outer
    for n in range(4):
        words += row("Debtors", 200 + 50 * n, ("1,197", xs[0]), ("9,302", xs[1]), ("1,031", xs[2]), ("6,464", xs[3]))
    words += row("Net assets", 600, ("799,980", xs[1]), ("7,584,817", xs[3]))
    table = parse_table(words, 2400, 3000)
    values = pick(table, "net_assets")[0].values
    assert {table.columns[c][1]: v[2] for c, v in values.items()} == {"cur": "799,980", "prior": "7,584,817"}


def test_misread_years_still_give_two_periods():
    assert year_groups(["2025", "2025", "2025", "2002", "2024", "2027"]) == [0, 0, 0, 1, 1, 1]


def test_ruling_line_is_not_a_nil_dash():
    assert not DASH.match("_") and DASH.match("-")


@pytest.mark.parametrize("label", ["Shareholder’s funds", "Shareholders’ funds", "Shareholders funds"])
def test_one_or_many_shareholders(label):
    words = [w("2025", 1500, 100), w("2024", 1900, 100)] + row(label, 300, ("3,554", 1500), ("117,925", 1900))
    assert pick(parse_table(words, 2400, 3000), "net_assets")


def test_before_impairment_is_not_operating_profit():
    words = [w("2024", 1500, 100), w("2023", 1900, 100)]
    words += row("Operating profit before impairment", 200, ("8,702", 1500), ("8,837", 1900))
    words += row("Operating profit", 300, ("8,702", 1500), ("6,854", 1900))
    hits = pick(parse_table(words, 2400, 3000), "operating_profit")
    assert [r.label for r in hits] == ["Operating profit"]


def test_total_heading_far_below_the_dates_is_still_a_heading():
    words = [w("2024", 1400, 100), w("2023", 2100, 100), w("Total", 1600, 260), w("8,603", 1600, 500),
             w("15,962", 2300, 500)]
    assert "Total" in [x.text for x in _heading_words(words, 115, 2400)[0]]


def test_operating_profit_before_financing_costs_is_still_operating_profit():
    words = [w("2026", 1500, 100), w("2025", 1900, 100)]
    words += row("Operating profit before financing costs", 200, ("6,789", 1500), ("(1)", 1900))
    assert pick(parse_table(words, 2400, 3000), "operating_profit")


def test_operating_profit_before_taxation_is_not_lost():
    # The measured reader files it under operating profit, newer ones under profit before tax.
    words = [w("2026", 1500, 100), w("2025", 1900, 100)]
    words += row("Operating profit/(loss) before taxation", 200, ("6,789", 1500), ("(1)", 1900))
    table = parse_table(words, 2400, 3000)
    assert pick(table, "operating_profit") or pick(table, "profit_before_tax")


def test_net_liabilities_page_counts_as_a_balance_sheet():
    assert MUST["bs"].search("Net Liabilities") and MUST["bs"].search("Shareholders’ deficit")


def test_subcolumns_of_a_single_year_are_not_two_years():
    inner = ["Stocks", "Cash at bank", "Debtors", "Creditors", "Deferred tax"]
    outer = ["Tangible assets", "Net current liabilities", "Total assets", "Net liabilities",
             "Called up capital", "Reserves"]
    words = []
    for n, label in enumerate(inner + outer):
        words += row(label, 200 + 50 * n, (f"{1000 + n:,}", 1500 if label in inner else 1900))
    table = parse_table(words, 2400, 3000)
    assert [name for _, name in table.columns] == ["cur"]
    assert pick(table, "net_assets")[0].values[0][0] == 1008


def test_discontinued_column_without_a_total_is_unsure():
    assert adjusted_columns([w("Discontinued", 1500, 100)], 100, 2400)
