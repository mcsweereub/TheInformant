"""Small tests for the parser pieces that real filings broke."""

from informant.sources.scan_ocr import Word
from informant.sources.scan_table import detect_unit, join_split_numbers, parse_number, year_groups


def w(text: str, x0: float, x1: float, y0: float = 100, y1: float = 130) -> Word:
    return Word(text, x0, y0, x1, y1, 90.0)


def test_parse_number_brackets_letters_and_decimals():
    assert parse_number("(15,781)")[0] == -15781
    assert parse_number("7l1,335")[0] == 711335       # 'l' read for 1
    assert parse_number("$31")[0] == 531              # '$' read for 5
    assert parse_number("458.7") == (458.7, 1)
    assert parse_number("Turnover") is None


def test_join_split_thousands():
    # Bettys 2020: Tesseract split "49,809" into "49" and "809".
    line = [w("Total", 0, 90), w("equity", 100, 210), w("49", 1578, 1619), w("809", 1637, 1697),
            w("50,293", 2111, 2227)]
    assert [x.text for x in join_split_numbers(line)] == ["Total", "equity", "49,809", "50,293"]


def test_columns_are_not_joined():
    line = [w("17", 1000, 1030), w("809", 1600, 1660)]  # note number, then a value far away
    assert [x.text for x in join_split_numbers(line)] == ["17", "809"]


def test_unit_ignores_numbers_and_stray_m():
    # Pip & Nut: "500,000" is a number, not a "'000" marker; Wates: a lone "m" is noise.
    words = [w("2024", 1500, 1580, 50, 80), w("2023", 1800, 1880, 50, 80), w("500,000", 1500, 1600),
             w("m", 2380, 2395)]
    assert detect_unit(words, 65, 3000) != "thousands"
    assert detect_unit(words, 65, 3000) != "millions"


def test_unit_split_pound_m():
    words = [w("£", 1500, 1515, 50, 80), w("m", 1518, 1540, 50, 80)]
    assert detect_unit(words, 65, 3000) == "millions"


def test_year_groups():
    assert year_groups(["2024", "2023"]) == [0, 1]
    assert year_groups(["2024", "2024", "2023", "2023"]) == [0, 0, 1, 1]
