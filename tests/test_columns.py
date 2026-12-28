"""Reading scanned pages column by column, on invented layouts.

"Words" are drawn as blocks, a different grey for each part of the page, and a stand-in for
Tesseract says which greys it was shown. One test at the end uses the real Tesseract.
"""

import pytest
from PIL import Image, ImageDraw, ImageFont

from informant.llm.reasons import find_quote
from informant.sources.accounts_pdf import tesseract_path
from informant.sources.columns import find_columns, is_blank, is_prose, read_in_columns

HEAD, LEFT, RIGHT, FOOT = 10, 30, 50, 70
NAMES = {HEAD: "heading", LEFT: "left", RIGHT: "right", FOOT: "footer"}


def _page():
    image = Image.new("L", (1600, 2200), 255)
    return image, ImageDraw.Draw(image)


def _lines(draw, x0, x1, y0, y1, grey):
    for n, y in enumerate(range(y0, y1, 44)):
        x = x0
        while x < x1:  # word lengths differ by line, so spaces don't line up down the page
            end = min(x1, x + 60 + (n * 37 + x) % 90)
            draw.rectangle((x, y, end, y + 22), fill=grey)
            x = end + 12


def _two_columns():
    image, draw = _page()
    _lines(draw, 120, 1480, 100, 190, HEAD)
    _lines(draw, 120, 760, 300, 1900, LEFT)
    _lines(draw, 840, 1480, 322, 1900, RIGHT)  # baselines needn't line up
    _lines(draw, 120, 1480, 2000, 2090, FOOT)
    return image


def _fake_ocr(seen, sentences=None):
    def ocr(image):
        greys = tuple(name for grey, name in NAMES.items() if image.histogram()[grey])
        seen.append(greys)
        return "\n".join([(sentences or {}).get(greys, f"words from the {' and '.join(greys)} part")] * 6)

    return ocr


def test_two_columns_are_read_one_after_the_other_between_the_full_width_parts():
    seen = []
    text = read_in_columns(_two_columns(), _fake_ocr(seen))
    assert list(dict.fromkeys(text.split("\n"))) == [
        "words from the heading part", "", "words from the left part",
        "words from the right part", "words from the footer part"]
    assert all(len(greys) == 1 for greys in seen)  # nothing was read across the page


def test_a_full_width_page_is_read_whole():
    image, draw = _page()
    _lines(draw, 120, 1480, 100, 2000, LEFT)
    assert find_columns(image) is None
    seen = []
    read_in_columns(image, _fake_ocr(seen))
    assert seen == [("left",)]


def test_a_table_with_a_wide_gap_is_read_whole():
    image, draw = _page()
    for y in range(300, 1900, 44):
        draw.rectangle((120, y, 500, y + 22), fill=LEFT)
        draw.rectangle((1100, y, 1480, y + 22), fill=RIGHT)
    figures = {("left",): "Cost of sales and other items of this kind", ("right",): "12,345 11,002"}
    seen = []
    read_in_columns(image, _fake_ocr(seen, figures))
    assert seen[-1] == ("left", "right")


def test_a_page_of_text_beside_a_photo_is_still_cut():
    prose = "the year was a hard one for our families"
    for texts in ({("left",): prose, ("right",): ""}, {("left",): "", ("right",): prose}):
        image, draw = _page()
        _lines(draw, 120, 760, 300, 1900, LEFT)
        _lines(draw, 840, 1480, 322, 1900, RIGHT)
        seen = []
        text = read_in_columns(image, _fake_ocr(seen, texts))
        assert text.splitlines() == [prose] * 6
        assert ("left", "right") not in seen


def test_a_few_figures_are_not_a_photo():
    assert is_blank("") and is_blank("TLG Make Lunch\n~ : i A")
    assert not is_blank("12,345\n11,002\n988")


def test_prose_is_told_from_table_columns():
    assert is_prose("\n".join(["the year was a hard one for our families"] * 5))
    assert not is_prose("\n".join(["Raising funds"] * 8))
    assert not is_prose("\n".join(["1,204 988"] * 8))
    assert not is_prose("one line of words only here")


@pytest.mark.skipif(tesseract_path() is None, reason="Tesseract isn't installed")
def test_tesseract_keeps_a_sentence_that_runs_down_one_column_together():
    import pytesseract

    pytesseract.pytesseract.tesseract_cmd = tesseract_path()
    left = ["Income from our bakery fell during", "the year because the second oven",
            "was out of service for many weeks", "while we waited for a spare part",
            "to arrive from the maker abroad."]
    right = ["Our volunteers gave more hours than", "in any earlier year and we thank",
             "each of them for the care they have", "shown to the people who visit us",
             "on every weekday of the winter."]
    image, draw = _page()
    font = ImageFont.load_default(size=34)
    for x, lines in ((120, left), (850, right)):
        for n, line in enumerate(lines):
            draw.text((x, 300 + n * 50), line, fill=0, font=font)

    text = read_in_columns(image, pytesseract.image_to_string)

    assert find_quote(" ".join(left), [(1, text)]) is not None
    assert find_quote(" ".join(right), [(1, text)]) is not None
