"""A discontinued operation: the year's profit is the whole-period line, not the continuing one.
All figures here are invented."""

import pytest

from informant.sources.scan_table import Row, Table, figures_from, pick


def table(*rows: tuple) -> Table:
    """rows: (label, this year, last year), or (label,) for a heading."""
    made = [Row(label, {i: (float(v), 1, str(v)) for i, v in enumerate(values)}, 100.0 + 10 * n)
            for n, (label, *values) in enumerate(rows)]
    return Table([(1000.0, "cur"), (1200.0, "prior")], "millions", made, 50.0)


TOP = [("Profit before tax", 60.0, 50.0), ("Tax", -12.0, -10.0)]


def profit(*rows: tuple) -> dict:
    figs = figures_from({"pl": table(*TOP, *rows)})
    return {year: (f.value / 1e6, "PBT + tax = PAT" in f.checks, f.unsure)
            for (name, year), f in figs.items() if name == "profit_after_tax"}


WHOLE = {"cur": (39.0, True, False), "prior": (43.0, True, False)}


def test_whole_period_line_is_read_and_checked():
    assert profit(("Profit for the period from continuing operations", 48.0, 40.0),
                  ("Discontinued operations",),
                  ("Profit/(loss) from discontinued operations, net of tax", -9.0, 3.0),
                  ("Profit/(loss) for the period", 39.0, 43.0)) == WHOLE


@pytest.mark.parametrize("continuing", ["Profit for the year", "Profit after tax"])
def test_continuing_line_that_doesnt_say_so(continuing):
    assert profit(("Continuing operations",), (continuing, 48.0, 40.0),
                  ("Loss for the year from discontinued operations", -9.0, 3.0),
                  ("Profit for the financial year", 39.0, 43.0)) == WHOLE


def test_discontinued_label_on_its_own_line():
    assert profit(("Profit for the year from continuing operations", 48.0, 40.0),
                  ("Discontinued operations",), ("Loss for the year", -9.0, 3.0),
                  ("Profit for the year", 39.0, 43.0)) == WHOLE


def test_no_continuing_line():
    assert profit(("Loss for the year from discontinued operations", -9.0, 3.0),
                  ("Profit for the year", 39.0, 43.0)) == WHOLE


def test_line_for_continuing_and_discontinued():
    assert profit(("Profit for the year from continuing operations", 48.0, 40.0),
                  ("Discontinued operations", -9.0, 3.0),
                  ("Profit for the year from continuing and discontinued operations", 39.0, 43.0)) == WHOLE


@pytest.mark.parametrize("heading", ["Earnings per share", "Statement of comprehensive income",
                                     "Pence per ordinary share"])
def test_rows_past_the_profit_and_loss_account_are_left_alone(heading):
    rows = pick(table(*TOP, ("Profit for the year from continuing operations", 48.0, 40.0),
                      ("Loss from discontinued operations", -9.0, 3.0),
                      ("Profit for the year", 39.0, 43.0), (heading,),
                      ("From discontinued operations", -1.1, 0.4),
                      ("Profit for the year", 4.8, 5.2)), "profit_after_tax")
    assert rows[0].values[0][0] == 39.0


def test_total_preferred_to_owners_and_minority_lines():
    rows = pick(table(("Profit for the year from continuing operations", 48.0, 40.0),
                      ("Loss from discontinued operations", -9.0, 3.0),
                      ("Profit for the year", 39.0, 43.0),
                      ("Profit for the year attributable to owners", 37.0, 41.0),
                      ("Profit for the year attributable to non-controlling interests", 2.0, 2.0)),
                "profit_after_tax")
    assert rows[0].values[0][0] == 39.0


def test_continuing_figure_is_not_checked_when_the_whole_year_line_is_unread():
    assert profit(("Profit for the year from continuing operations", 48.0, 40.0),
                  ("Loss from discontinued operations", -9.0, 0.0)) == {
        "cur": (48.0, True, True), "prior": (40.0, True, False)}


def test_without_a_discontinued_operation_nothing_changes():
    assert profit(("Profit for the year", 48.0, 40.0),
                  ("Profit for the year attributable to owners", 46.0, 39.0)) == {
        "cur": (48.0, True, False), "prior": (40.0, True, False)}
