"""Group and company statements side by side, shaped like a charity's sideways pages (one sheet
per half, each with its own heading and labels) and like Group/Company columns in one table."""

import io

import pytest
from PIL import Image, ImageDraw

from informant.sources import scan_backfill
from informant.sources.scan_ocr import ScanPdf, Word, choose
from informant.sources.scan_spread import gutter, own_page
from informant.sources.scan_table import figures_from, parse_table


def w(text, x1, y, width=120):
    return Word(text, x1 - width, y, x1, y + 30, 90.0)


def row(label, y, *cells):
    return [w(label, 500, y, 400)] + [w(t, x, y) for t, x in cells]


# --- finding the fold ---------------------------------------------------------------------------


def sheet(width, height, *blocks):
    """A white page with a scanner's black top and bottom edges and some lines of "print"."""
    img = Image.new("L", (width, height), 255)
    draw = ImageDraw.Draw(img)
    draw.rectangle((0, 0, width, height // 30), fill=0)
    draw.rectangle((0, height - height // 30, width, height), fill=0)
    for x0, x1 in blocks:
        for y in range(height // 8, height * 7 // 8, 60):
            draw.rectangle((x0, y, x1, y + 20), fill=0)
    return img


def test_a_sideways_page_with_a_blank_middle_is_cut_there():
    cut = gutter(sheet(3500, 2480, (260, 1450), (1900, 3200)))
    assert 1450 < cut < 1900


@pytest.mark.parametrize("img", [
    sheet(2480, 3500, (200, 900), (1500, 2300)),  # upright page
    sheet(3500, 2480, (200, 3300)),  # one wide table
    sheet(3500, 2480, (200, 1750), (1830, 3300)),  # a narrow gap between columns
    sheet(3500, 2480, (200, 1300)),  # nothing on the right
])
def test_other_pages_are_left_whole(img):
    assert gutter(img) is None


def test_the_reader_can_take_one_half_of_a_filed_page():
    buf = io.BytesIO()
    sheet(3500, 2480, (260, 1450), (1900, 3200)).save(buf, "PDF", resolution=300)
    pdf = ScanPdf(buf.getvalue())
    left, right = pdf.image(0, 0), pdf.image(0, 1)
    assert left.width + right.width == pdf.image(0).width and left.width > 1450


def test_a_half_without_its_own_heading_is_the_rest_of_the_other_one():
    assert own_page("Transforming Lives Ltd\nConsolidated Balance Sheet\nNotes 2025")
    assert not own_page("Capital and reserves\nCalled up share capital 100")
    assert not own_page("Balance Sheet (continued)\nCreditors 1,000")


# --- choosing which half to read ----------------------------------------------------------------

FIGURES = " ".join(f"{n},000" for n in range(10, 30))


def page(title):
    return f"Transforming Lives Ltd\n{title}\nNet assets {FIGURES}"


def test_the_charitys_own_half_is_never_read_in_group_accounts():
    texts = [page("Consolidated Balance Sheet"), page("Charity Balance Sheet as at 31 December 2024"),
             page("Charity Balance Sheet as at 31 December 2025"), page("Consolidated Statement of Cash Flows")]
    chosen = choose(texts, units=[(24, 0), (24, 1), (27, 0), (27, 1)])
    assert chosen["bs"] == [[24, 0, False]]
    assert chosen["cf"] == [[27, 1, False]]


def test_the_groups_half_may_be_on_the_right():
    texts = [page("Company Balance Sheet"), page("Group Balance Sheet")]
    assert choose(texts, units=[(3, 0), (3, 1)])["bs"] == [[3, 1, False]]


def test_two_halves_that_do_not_say_whose_they_are_are_unsure():
    chosen = choose([page("Balance Sheet"), page("Balance Sheet")], units=[(3, 0), (3, 1)])
    assert [ref[2] for ref in chosen["bs"]] == [True, True]


def test_a_company_that_is_not_a_group_keeps_its_half():
    texts = [page("Company Balance Sheet"), page("Company Statement of Cash Flows")]
    assert choose(texts, units=[(3, 0), (3, 1)])["bs"] == [[3, 0, False]]


class TwoHalves:
    """Stands in for ScanPdf: remembers which part of which page was asked for."""

    def __init__(self):
        self.asked = []

    def __len__(self):
        return 40

    def image(self, number, side=None):
        self.asked.append((number, side))
        return Image.new("L", (2400, 3000), 255)


@pytest.mark.parametrize("unsure", [False, True])
def test_a_half_page_is_read_alone_and_keeps_its_doubt(monkeypatch, unsure):
    words = [w("2025", 1500, 100), w("2024", 1900, 100), w("£", 1500, 140, 20)]
    words += row("Total assets less liabilities", 250, ("3,365,750", 1500), ("3,486,327", 1900))
    words += row("Net assets", 300, ("3,365,750", 1500), ("3,486,327", 1900))
    words += row("Total equity", 350, ("3,365,750", 1500), ("3,486,327", 1900))
    monkeypatch.setattr(scan_backfill, "tesseract_words", lambda img, psm: words)
    pdf = TwoHalves()
    got = scan_backfill.read_filing(pdf, {"pl": [], "bs": [[24, 1, unsure]], "cf": []}, "tess4")
    reading = got["readings"]["net_assets/cur"]
    assert pdf.asked == [(24, 1)]
    assert (reading["value"], reading["page"], reading["unsure"]) == (3365750, 25, unsure)


# --- group and company columns in one table -----------------------------------------------------


def four_columns(*headings):
    xs = (1100, 1400, 1800, 2100)
    words = [w(text, x, 40, 200) for text, x in headings]
    words += [w(year, x, 100) for year, x in zip(("2025", "2024", "2025", "2024"), xs, strict=True)]
    for n, label in enumerate(["Investments", "Debtors", "Cash at bank", "Net assets"]):
        cells = (f"{2000 + n:,}", f"{1900 + n:,}", f"{100 + n:,}", f"{90 + n:,}")
        words += row(label, 200 + 50 * n, *zip(cells, xs, strict=True))
    return words


def net_assets(words):
    figures = figures_from({"bs": parse_table(words, 2400, 3000)})
    return {slot: (f.raw, f.unsure) for (name, slot), f in figures.items() if name == "net_assets"}


def test_group_columns_on_the_left_are_read():
    words = four_columns(("Group", 1350), ("Company", 2050))
    assert net_assets(words) == {"cur": ("2,003", False), "prior": ("1,903", False)}


def test_group_columns_on_the_right_are_read():
    words = four_columns(("Company", 1350), ("Group", 2050))
    assert net_assets(words) == {"cur": ("103", False), "prior": ("93", False)}


@pytest.mark.parametrize("headings", [(), (("Group", 1350), ("Group", 2050))])
def test_a_repeated_pair_of_years_with_no_telling_heading_is_unsure(headings):
    assert net_assets(four_columns(*headings)) == {"cur": ("2,003", True), "prior": ("1,903", True)}


def test_a_long_title_naming_the_company_does_not_decide():
    words = four_columns()
    words += [w("Company", 1300, 40, 200), w("Balance", 1550, 40, 200), w("Sheet", 1800, 40, 200)]
    assert net_assets(words)["cur"] == ("2,003", True)


def test_the_plain_half_beside_the_groups_is_not_a_second_choice():
    texts = [page("Group Balance Sheet"), page("Balance Sheet")]
    assert choose(texts, units=[(3, 0), (3, 1)])["bs"] == [[3, 0, False]]
