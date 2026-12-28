"""Tests for the decision rules of the scanned-accounts reader."""

from datetime import date

from informant.sources.scan_backfill import combine, merge_engines
from informant.sources.scan_ocr import Word
from informant.sources.scan_totals import total_columns


def reading(value, raw="1,000", checks=(), failed=()):
    return {"value": value, "raw": raw, "checks": list(checks), "failed": list(failed), "page": 3}


def filing(year, **readings):
    return {"made_up": date(year, 12, 31), "filed_on": None, "url": f"u{year}", "currency": "GBP",
            "readings": {k.replace("__", "/"): v for k, v in readings.items()}}


def test_matching_next_year_verifies():
    periods, doubtful = combine([filing(2024, turnover__prior=reading(5e6)),
                                 filing(2023, turnover__cur=reading(5e6))])
    assert periods[0]["turnover"] == 5e6 and periods[0]["unverified"] == [] and not doubtful


def test_disagreement_without_checks_is_flagged():
    periods, doubtful = combine([filing(2024, cash__prior=reading(7e6)), filing(2023, cash__cur=reading(9e6))])
    assert periods[0]["cash"] == 9e6 and periods[0]["unverified"] == ["cash"] and doubtful == {0, 1}


def test_checked_restatement_takes_the_later_accounts():
    periods, _ = combine([filing(2024, net_assets__prior=reading(8e6, checks=["x"])),
                          filing(2023, net_assets__cur=reading(9e6, checks=["x"]))])
    assert periods[0]["net_assets"] == 8e6 and periods[0]["notes"]


def test_missing_filing_is_not_matched():
    periods, _ = combine([filing(2024, turnover__prior=reading(1.0)), filing(2021, turnover__cur=reading(2.0))])
    assert [p["period_end"] for p in periods] == ["2023-12-31", "2021-12-31"]


def test_two_tesseract_modes_agreeing_is_not_a_check():
    merged = merge_engines({"tess4": reading(5.0), "tess6": reading(5.0)})
    assert not merged["checks"]
    assert merge_engines({"tess4": reading(5.0), "rapid": reading(5.0)})["checks"]


def test_unit_disagreement_removes_checks():
    merged = merge_engines({"tess4": reading(5e3, "5", ["x"]), "rapid": reading(5e6, "5", ["x"])})
    assert not merged["checks"] and merged["failed"]


def word(text, x1, y=100, width=80):
    return Word(text, x1 - width, y - 15, x1, y + 15)


def test_segment_total_columns_are_chosen():
    # Retail | Online | Total (this year) | Total (last year)
    words = [word("Total", 1800, 60), word("Total", 2100, 60), word("2024", 1800), word("2023", 2100),
             word("111", 1200, 200), word("222", 1500, 200), word("333", 1800, 200), word("300", 2100, 200)]
    anchors, ignore = total_columns(words, [1200, 1500, 1800, 2100], 100, 2480, 2)
    assert anchors == [(1800, 0), (2100, 1)]
    assert ignore(words[4]) and ignore(words[5]) and not ignore(words[6])


def test_plain_two_column_page_is_left_alone():
    assert total_columns([word("Total", 1800)], [1500, 1800], 100, 2480, 2) is None
