"""Faults found reading real bank and insurer scans (scripts/bank_bench). No real OCR."""

import pytest

from informant.sources import scan_backfill
from informant.sources.scan_ocr import Word, choose
from informant.sources.scan_table import Row, Table, detect_unit, pick


def _unit(*tokens: str) -> str | None:
    return detect_unit([Word(t, i * 100, 500, i * 100 + 80, 520) for i, t in enumerate(tokens)], 0, 1000)


def test_a_company_number_is_not_a_thousands_mark():
    assert _unit("£", "Number:", "00068835") == "units"
    assert _unit("£", "No.", "00006369.") == "units"
    assert {_unit("£000"), _unit("£'000"), _unit("£000."), _unit("£'000s")} == {"thousands"}


def _table(*rows: tuple[str, float]) -> Table:
    return Table([(500.0, "cur")], "units",
                 [Row(label, {0: (v, 0, str(v))}, float(y)) for y, (label, v) in enumerate(rows)], 0.0)


def test_operating_income_is_a_banks_top_line_unless_bad_debts_already_came_off():
    plain = _table(("Net Interest Income", 9), ("Operating Income", 10), ("Impairment charge", -1))
    assert [r.label for r in pick(plain, "total_income")] == ["Operating Income"]
    after = _table(("Credit loss expense on financial assets", -2), ("Other operating income", 1),
                   ("Net operating income", 8))
    assert pick(after, "total_income") == []


def test_a_mutuals_members_funds_are_its_equity():
    assert [r.label for r in pick(_table(("Members' funds", 34)), "net_assets")] == ["Members' funds"]


def test_statement_headings_survive_a_speck_or_lost_letters():
    figures = " 1,234" * 12
    pages = [f"Statement of.Profit or Loss\n{figures}", f"Statement of financial posi\n{figures}"]
    chosen = choose(pages, "insurer")
    assert (chosen["pl"], chosen["bs"]) == ([0], [1])


def _page(words: str, *rows: tuple[str, float]) -> tuple[Table, list[Word]]:
    return _table(*rows), [Word(w, 0, 0, 1, 1) for w in words.split()]


@pytest.mark.parametrize("candidates", [[0, 1], [1, 0]])
def test_an_insurers_two_account_pages_are_read_as_one(monkeypatch, candidates):
    pages = [_page("£ TECHNICAL ACCOUNT", ("Gross premiums written", 36)),
             _page("£ NON-TECHNICAL ACCOUNT", ("Balance on the technical account", 4),
                   ("Investment income", 1), ("Profit on ordinary activities before tax", 5))]
    monkeypatch.setattr(scan_backfill, "_table", lambda pdf, number, engine, wanted: pages[number])
    readings = scan_backfill.read_filing([None, None], {"pl": candidates}, "tess4", "insurer")["readings"]
    assert readings["gross_written_premiums/cur"]["value"] == 36
    assert readings["profit_before_tax/cur"]["value"] == 5
    assert "rows above sum to it" in readings["profit_before_tax/cur"]["checks"]
