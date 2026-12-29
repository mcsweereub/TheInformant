"""A wrong unit scales every row alike, so arithmetic, a second engine and the next year's
filing can all agree on it. Where a filing's statements disagree on the unit, only a page
whose own column headings state it is believed. No real OCR."""

from datetime import date

from informant.sources.scan_backfill import combine, merge_engines
from informant.sources.scan_ocr import Word
from informant.sources.scan_table import Row, Table, figures_from, unit_and_source


def _words(*placed: tuple[str, float]) -> list[Word]:
    return [Word(t, i * 100, y - 10, i * 100 + 80, y + 10) for i, (t, y) in enumerate(placed)]


def _source(*placed: tuple[str, float], header_y: float = 200) -> tuple[str | None, bool]:
    return unit_and_source(_words(*placed), header_y, 1000)


def test_a_unit_in_the_column_headings_is_stated():
    assert _source(("£000", 220)) == ("thousands", True)
    assert _source(("£", 220)) == ("units", True)


def test_a_unit_from_elsewhere_on_the_page_is_not_stated():
    assert _source(("£000", 900)) == ("thousands", False)
    assert _source(("£", 900)) == ("units", False)
    # the shape of the real bug: "£" over the columns, a thousands mark far below
    assert _source(("£", 220), ("000", 950)) == ("thousands", False)


def test_without_year_headings_nothing_is_stated():
    assert _source(("£000", 30), header_y=-1) == ("thousands", False)


def _table(unit: str | None, stated: bool, label: str) -> Table:
    return Table([(500.0, "cur")], unit, [Row(label, {0: (5.0, 0, "5")}, 1.0)], 0.0, unit_stated=stated)


def _figures(pl: tuple[str | None, bool], bs: tuple[str | None, bool]):
    figures = figures_from({"pl": _table(*pl, "Turnover"), "bs": _table(*bs, "Net assets")})
    return figures[("turnover", "cur")], figures[("net_assets", "cur")]


def test_differing_units_mark_the_statement_whose_headings_dont_say():
    turnover, net_assets = _figures(("units", True), ("thousands", False))
    assert net_assets.unsure and net_assets.unit_doubt
    assert not turnover.unsure and not turnover.unit_doubt


def test_differing_units_stated_by_both_headings_are_believed():
    turnover, net_assets = _figures(("units", True), ("thousands", True))
    assert not turnover.unsure and not net_assets.unsure


def test_one_shared_unit_needs_no_heading():
    turnover, net_assets = _figures(("thousands", False), ("thousands", False))
    assert not turnover.unsure and not net_assets.unsure


def test_a_missing_unit_is_not_a_difference():
    turnover, net_assets = _figures(("thousands", False), (None, False))
    assert not turnover.unsure and not net_assets.unsure and net_assets.value == 5000


def _reading(value=5e6, doubt=False, stated=False) -> dict:
    return {"value": value, "raw": "5,000", "checks": ["x"], "failed": [], "unsure": doubt,
            "unit_doubt": doubt, "unit_stated": stated}


def test_another_engine_repeating_the_unit_does_not_clear_the_doubt():
    merged = merge_engines({"tess4": _reading(doubt=True), "rapid": _reading()})
    assert merged["unsure"] and merged["unit_doubt"]


def test_another_engine_reading_the_unit_in_the_headings_clears_it():
    merged = merge_engines({"tess4": _reading(doubt=True), "rapid": _reading(stated=True)})
    assert not merged["unsure"] and merged["unit_stated"]


def _filing(year: int, **readings) -> dict:
    return {"made_up": date(year, 12, 31), "filed_on": None, "url": f"u{year}", "currency": "GBP",
            "readings": {k.replace("__", "/"): v for k, v in readings.items()}}


def test_the_next_filing_repeating_the_unit_does_not_verify_it():
    for newer, older in ((_reading(), _reading(doubt=True)), (_reading(doubt=True), _reading())):
        periods, doubtful = combine([_filing(2024, net_assets__prior=newer), _filing(2023, net_assets__cur=older)])
        assert periods[0]["unverified"] == ["net_assets"] and doubtful
        assert "different units" in periods[0]["notes"][0]


def test_the_next_filing_stating_the_unit_in_its_headings_verifies_it():
    periods, _ = combine([_filing(2024, net_assets__prior=_reading(stated=True)),
                          _filing(2023, net_assets__cur=_reading(doubt=True))])
    assert periods[0]["unverified"] == []
