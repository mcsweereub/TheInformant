"""Figures shown at the wrong scale that no arithmetic check can see (all rows scale alike). The
pages are invented, shaped like the ones that went wrong. No real OCR."""

from datetime import date

from informant.sources.scan_backfill import combine, currency_of, merge_engines, share_headings
from informant.sources.scan_ocr import Word, choose
from informant.sources.scan_table import find_columns, join_lost_points, parse_table, pick, unit_and_source


def _at(text: str, x: float, y: float, width: float = 0) -> Word:
    return Word(text, x, y - 10, x + (width or 14 * len(text)), y + 10)


def _unit(*words: Word) -> tuple[str | None, bool]:
    return unit_and_source(list(words), 200, 1000)


def test_a_name_ending_in_fm_is_not_millions():
    assert _unit(_at("AFM", 100, 40), _at("Item", 100, 600), _at("£", 500, 220), _at("£", 700, 220)) \
        == ("units", True)


def test_a_misread_pound_sign_still_gives_millions():
    assert _unit(_at("fm", 500, 220))[0] == "millions"
    assert _unit(_at("(Em", 500, 220))[0] == "millions"


def test_signs_over_the_columns_beat_a_unit_elsewhere_on_the_page():
    words = (_at("£", 500, 220), _at("£", 700, 220), _at("£m", 100, 900))
    assert _unit(*words) == ("units", True)


def test_one_stray_sign_near_the_headings_does_not():
    assert _unit(_at("£", 500, 220), _at("£000", 100, 900)) == ("thousands", False)


def test_a_number_and_the_digit_after_its_lost_point_are_joined():
    line = [_at("233", 500, 100, 50), _at("9)", 556, 100, 20), _at("197", 700, 100, 50)]
    assert [w.text for w in join_lost_points(line)] == ["233.9)", "197"]


def test_figures_far_apart_are_not_joined():
    line = [_at("12", 300, 100, 30), _at("5", 700, 100, 14)]
    assert [w.text for w in join_lost_points(line)] == ["12", "5"]


def _page(unit: str, rows: list[tuple[str, str, str]]):
    words = [_at("2025", 600, 100), _at("2024", 800, 100), _at(unit, 620, 130), _at(unit, 820, 130)]
    for n, (label, cur, prior) in enumerate(rows):
        y = 200 + 40 * n
        words += [_at(w, 50 + 110 * i, y, 90) for i, w in enumerate(label.split())]
        words += [_at(cur, 600, y, 56), _at(prior, 800, y, 56)]
    return parse_table(words, 1000, 1400)


def test_a_millions_table_that_kept_only_some_points_doubts_the_whole_numbers():
    table = _page("£m", [("Revenue", "1,797.9", "1,536.4"), ("Cost of sales", "1,507.3", "1291"),
                         ("Operating profit", "567", "479"), ("Interest", "215", "92")])
    row = next(r for r in table.rows if r.label == "Operating profit")
    assert row.lost_point == {0, 1}


def test_a_table_in_whole_millions_is_not_doubted():
    table = _page("£m", [("Revenue", "1,797", "1,536"), ("Cost of sales", "1,507", "1,291"),
                         ("Operating profit", "567", "479"), ("Earnings per share", "12.5", "11.0"),
                         ("Gross profit", "290", "244")])
    assert not any(r.lost_point for r in table.rows)


def _reading(value=5e6, raw="5,000", stated=True, **more) -> dict:
    return {"value": value, "raw": raw, "checks": ["x"], "failed": [], "unit_stated": stated, **more}


def _filing(year: int, **readings) -> dict:
    return {"made_up": date(year, 12, 31), "filed_on": None, "url": f"u{year}", "currency": "GBP",
            "readings": {k.replace("__", "/"): v for k, v in readings.items()}}


def test_another_engine_that_kept_the_point_is_preferred():
    merged = merge_engines({"tess4": _reading(567e6, "567", lost_point=True, unsure=True),
                            "rapid": _reading(56.7e6, "56.7")})
    assert merged["value"] == 56.7e6 and merged["checks"] and not merged.get("unsure")


def test_a_unit_the_headings_dont_state_is_not_checked():
    periods, doubtful = combine([_filing(2024, net_assets__cur=_reading(stated=False))])
    assert periods[0]["unverified"] == ["net_assets"] and doubtful == {0}


def test_another_filing_stating_the_unit_confirms_it():
    periods, _ = combine([_filing(2025, net_assets__prior=_reading()),
                          _filing(2024, net_assets__cur=_reading(stated=False))])
    assert periods[0]["unverified"] == []


def test_an_implausibly_large_figure_is_never_checked():
    huge = _reading(1.9e12, "1,900,000")
    periods, _ = combine([_filing(2025, net_assets__prior=huge), _filing(2024, net_assets__cur=huge)])
    assert periods[0]["unverified"] == ["net_assets"] and "too large" in periods[0]["notes"][0]


def test_the_largest_banks_deposits_pass_a_trillion():
    periods, _ = combine([_filing(2024, customer_deposits__cur=_reading(1.3e12, "1,300,000"))])
    assert periods[0]["unverified"] == []


def test_a_year_from_two_filings_has_one_source_whatever_the_order():
    own = _filing(2024, cash__cur=_reading(page=5), net_assets__cur=_reading(page=5),
                  turnover__cur=_reading(page=4))
    later = _filing(2025, cash__prior=_reading(page=30), net_assets__prior=_reading(page=30),
                    turnover__prior=_reading(page=29), operating_profit__prior=_reading(page=29))
    for readings in (later["readings"], dict(reversed(later["readings"].items()))):
        periods, _ = combine([{**later, "readings": readings}, own])
        year = next(p for p in periods if p["period_end"] == "2024-12-31")
        assert year["source_url"] == "u2024" and year["pages"] == [4, 5]
        assert year["notes"] == ["operating_profit to 2024-12-31: from the accounts made up to "
                                 "2025-12-31 (page 29), not the linked ones"]


def test_dollars_and_millions_printed_as_two_words():
    assert _unit(_at("$", 500, 190, 8), _at("million", 512, 190, 60)) == ("millions", True)
    assert _unit(_at("$", 500, 220, 8), _at("thousand", 512, 220, 60)) == ("thousands", True)


def test_a_unit_one_engine_read_in_small_print_beats_a_smaller_one():
    merged = merge_engines({"tess4": _reading(74000.0, "74,000", stated=False),
                            "rapid": _reading(74e9, "74,000")})
    assert merged["value"] == 74e9 and merged["checks"]


def _tokens(*tokens: str) -> list[Word]:
    return [_at(t, 100 * i, 100) for i, t in enumerate(tokens)]


def test_dollar_headings_give_dollars():
    assert currency_of(_tokens("USD'000", "USD'000")) == "USD"
    assert currency_of(_tokens("USD’000", "USD’000", "£5")) == "USD"
    assert currency_of(_tokens("£000", "£000", "USD'000", "USD'000")) == "GBP"


def test_a_ruled_line_beside_a_year_heading_does_not_lose_the_column():
    for first in ("2024]", "2024|", "20241"):
        columns, _ = find_columns([[_at(first, 500, 100), _at("2023", 700, 100), _at("2022", 900, 100)]])
        assert [year for _, year in columns] == ["2024", "2023", "2022"]
    assert find_columns([[_at("20241", 500, 100), _at("20231", 700, 100)]]) is None


def test_a_numbered_note_ranks_below_the_statement():
    rows = "\n".join(f"row {n},000" for n in range(100, 130))
    note = ("16. Investments in joint ventures\nthe group income statement\nSales 1,000\n"
            f"{rows}\nProfit before taxation 1,000")
    real = f"Group income statement\nRevenue 9,000\nProfit before taxation 1,000\n{rows[:200]}"
    assert choose([note, real])["pl"][0] == 1


def test_year_headings_with_specks_or_beside_a_notes_heading_are_found():
    for line in (("2024", "‘2023"), ("NOTES", "31.3.25", "31.3.24")):
        columns, _ = find_columns([_tokens(*line)])
        assert len(columns) == 2


def test_a_heading_one_engine_read_counts_for_the_same_page_and_unit():
    def engine(stated, page=3, unit="thousands"):
        return {"readings": {"cash/cur": _reading(stated=stated, page=page, unit=unit)}}

    shared = share_headings({"tess4": engine(True), "tess6": engine(False), "rapid": engine(False, unit="units")})
    assert shared["tess6"]["readings"]["cash/cur"]["unit_stated"]
    assert not shared["rapid"]["readings"]["cash/cur"]["unit_stated"]


def test_the_same_unit_over_each_column_is_stated_even_with_no_year_headings():
    words = [_at("Note", 100, 400), _at("£000", 500, 400), _at("£000", 700, 400)]
    assert unit_and_source(words, -1.0, 1000) == ("thousands", True)
    words = [_at("over", 100, 400), _at("£000", 500, 400), _at("£000", 700, 400)]
    assert unit_and_source(words, -1.0, 1000) == ("thousands", False)


def test_millions_in_brackets_and_euros_in_brackets():
    assert _unit(_at("millions)", 500, 190))[0] == "millions"
    assert currency_of(_tokens("(€", "in", "millions)")) == "EUR"


def test_the_newest_year_printed_a_line_higher_is_still_a_column():
    lines = [[_at("2024", 500, 180)], [_at("2023", 700, 200), _at("2022", 900, 200)]]
    columns, _ = find_columns(lines)
    assert [year for _, year in columns] == ["2024", "2023", "2022"]
    far = [[_at("2024", 500, 40)], [_at("2023", 700, 200), _at("2022", 900, 200)]]
    assert [year for _, year in find_columns(far)[0]] == ["2023", "2022"]


def test_one_kind_of_sale_is_not_turnover_where_there_is_a_total():
    table = _page("£m", [("Sales of units", "397", "544"), ("Total revenue", "1,626", "1,766")])
    assert pick(table, "turnover")[0].label == "Total revenue"
