"""Group accounts hold two balance sheets: the group's must be read, or the figure marked
unverified. All text here is invented."""

from datetime import date

import pytest
from PIL import Image

from informant.sources import scan_backfill
from informant.sources.scan_group import looks_like_balance_sheet, page_owner
from informant.sources.scan_ocr import MUST, QUICK_WIDTH, Word, choose, is_unsure, quick_size
from informant.sources.scan_table import parse_table, pick

FIGURES = "\n".join(f"Row {n},000 {n + 1},000" for n in range(10, 30))
SHEET = f"Non-current assets\nCurrent assets\nTotal assets\nCurrent liabilities\nTotal liabilities\n{FIGURES}\n" \
        "Net assets 9,000\nTotal equity 9,000"
INCOME = f"Consolidated income statement\nRevenue 90,000\n{FIGURES}\nProfit before tax 5,000"
CASH = f"Consolidated cash flow statement\n{FIGURES}\nCash and cash equivalents 1,000"
OWN = f"{SHEET}\nThe Company has taken the exemption in section 408 of the Companies Act 2006."
OTHER = "Notes to the financial statements\nNothing to see"


def report(**pages):
    """60 pages: the group's income statement on 10, its cash flow on 13, and those given."""
    texts = [OTHER] * 60
    texts[10], texts[13] = INCOME, CASH
    for place, text in pages.items():
        texts[int(place[1:])] = text
    return texts


def test_the_groups_sheet_beats_the_companys_with_more_figures():
    texts = report(p12=f"Balance sheet\n{SHEET}", p45=f"Company balance sheet\n{FIGURES}\n{OWN}")
    refs = choose(texts)["bs"]
    assert refs == [12, [45, None, True]]


def test_plain_headings_are_told_apart_by_the_company_exemption_and_the_distance():
    assert choose(report(p12=f"Balance sheet\n{SHEET}", p45=f"Balance sheet\n{FIGURES}\n{OWN}"))["bs"][0] == 12
    assert choose(report(p12=f"Balance sheet\n{SHEET}", p45=f"Balance sheet\n{FIGURES}\n{SHEET}"))["bs"][0] == 12


def test_only_the_companys_sheet_found_is_unsure():
    assert choose(report(p45=f"Company balance sheet\n{OWN}"))["bs"] == [[45, None, True]]


def test_a_plain_sheet_far_from_the_groups_statements_is_unsure():
    assert choose(report(p45=f"Balance sheet\n{SHEET}"))["bs"] == [[45, None, True]]


def test_a_plain_sheet_with_no_other_statement_to_place_it_by_is_unsure():
    texts = [OTHER] * 20
    texts[9] = f"Balance sheet\n{SHEET}"
    assert choose(texts, group=True)["bs"] == [[9, None, True]]
    texts[9] = f"Consolidated balance sheet\n{SHEET}"
    assert choose(texts, group=True)["bs"] == [9]


def test_a_lost_heading_is_forgiven_beside_the_other_statements_only():
    assert choose(report(p12=SHEET, p45=f"Company balance sheet\n{OWN}"))["bs"][0] == 12
    assert choose(report(p30=SHEET))["bs"] == []


def test_accounts_that_are_not_a_groups_are_left_alone():
    texts = [OTHER] * 40
    texts[5] = INCOME.replace("Consolidated income", "Income")
    texts[30] = f"Company balance sheet\n{OWN}"
    assert choose(texts)["bs"] == [30]


def test_companies_house_can_say_it_is_a_group_when_no_heading_does():
    texts = [OTHER] * 40
    texts[5] = INCOME.replace("Consolidated income", "Income")
    texts[30] = f"Balance sheet\n{OWN}"
    assert not is_unsure(choose(texts)["bs"][0])
    assert is_unsure(choose(texts, group=True)["bs"][0])


@pytest.mark.parametrize("top,whose", [
    ("Consolidated balance sheet", "group"),
    ("Group statement of financial position", "group"),
    ("Group and company balance sheets", "group"),
    ("Balance sheet\nGroup Company", "group"),
    ("Consolidated and Society balance sheets", "group"),
    ("Consolidated and \u2018Society balance sheets", "group"),
    ("Consolidated and Company Statements of Financial Position", "group"),
    ("Group and Academy Trust balance sheets", "group"),
    ("Foo Group and Sons Limited company balance sheet", "company"),
    ("Company balance sheet", "company"),
    ("Parent Company Statement of Financial Position", "company"),
    ("Company\nBalance sheet", "company"),
    ("Balance sheet of the parent company", "company"),
    ("The Foo Company Limited balance sheet", None),
    ("Foo Group Limited\nBalance sheet", None),
    ("Balance sheet\nFoo Group Limited", None),
    ("Foo Group plc\nCompany balance sheet", "company"),
    ("Foo Limited (company number 01234567)\nBalance sheet", None),
])
def test_whose_page_it_is(top, whose):
    heading = next(line for line in top.splitlines() if "alance sheet" in line or "tatement" in line)
    assert page_owner(heading, f"{top}\n{FIGURES}") == whose


def test_words_that_only_look_like_the_company_exemption():
    for line in ("Profit for the year attributable to owners of the Company", "Profit and loss account 1,000\n"
                 "Approved by the board and signed on behalf of the company"):
        assert page_owner("Balance sheet", f"Balance sheet\n{FIGURES}\n{line}") is None
    line = "The loss for the financial year dealt with in the accounts of the parent company was 1,000"
    assert page_owner("Balance sheet", f"Balance sheet\n{FIGURES}\n{line}") == "company"


def test_a_plural_heading_is_found():
    assert choose([f"Consolidated and Company Statements of Financial Position\n{SHEET}"], group=True)["bs"] == [0]


def test_rows_of_a_note_are_not_a_balance_sheet():
    assert looks_like_balance_sheet(SHEET)
    assert not looks_like_balance_sheet(f"Current assets 1,000\nCurrent liabilities 2,000\nTotal assets 5\n{FIGURES}\nNet assets 3")


def test_the_group_flag_reaches_the_page_finder(monkeypatch):
    seen = []
    monkeypatch.setattr(scan_backfill, "ScanPdf", lambda data: data)
    monkeypatch.setattr(scan_backfill, "rapid_available", lambda: False)
    monkeypatch.setattr(scan_backfill, "read_filing", lambda *a: {"currency": "GBP", "readings": {}})
    monkeypatch.setattr(scan_backfill, "find_pages", lambda pdf, workers, sector, group: seen.append(group) or {})
    for group in (True, False):
        filing = scan_backfill.Filing(date(2025, 6, 30), None, "u", "k", lambda: b"", group)
        scan_backfill.backfill([filing])
    assert seen == [True, False]


def test_a_figure_from_an_unsure_page_is_never_verified(monkeypatch):
    def words(*rows):
        return [Word(t, x - 100, y, x, y + 30, 90.0) for y, cells in rows for t, x in cells]

    page = words((100, [("Balance", 300), ("sheet", 420), ("£000", 1400)]), (200, [("2025", 1400), ("2024", 1800)]),
                 (400, [("Net", 200), ("assets", 320), ("5,000", 1400), ("4,000", 1800)]),
                 (500, [("Total", 200), ("equity", 320), ("5,000", 1400), ("4,000", 1800)]))
    monkeypatch.setattr(scan_backfill, "tesseract_words", lambda img, psm: page)
    monkeypatch.setattr(scan_backfill, "words_with_inverted_boxes", lambda img, psm: None)

    class Pdf:
        def image(self, number, side=None):
            return Image.new("L", (2400, 3000), 255)

    def net(ref):
        got = scan_backfill.read_filing(Pdf(), {"bs": [ref]}, "tess4")["readings"]["net_assets/cur"]
        assert got["value"] == 5e6
        return scan_backfill.passed(got)

    assert net(7) and not net([7, None, True])


def test_words_run_together_by_a_quick_read_still_count():
    # as in DFS Furniture's 2022 accounts: "Totalequity", "Non-currentassets"
    assert MUST["bs"].search("Totalequity 268.9 284.5") and MUST["bs"].search("Netassets 237.1 268.9")
    assert looks_like_balance_sheet("Non-currentassets\nCurrentassets\nTotalassets 9\nCurrentliabilities\nNetassets 3")


def test_a_sideways_pages_print_is_kept_as_large_as_an_upright_ones():
    upright, sideways = quick_size(Image.new("L", (2500, 3500))), quick_size(Image.new("L", (3500, 2500)))
    assert upright.width == QUICK_WIDTH and sideways.width == round(QUICK_WIDTH * 1.4)
    assert quick_size(Image.new("L", (800, 600))).width == 800  # never enlarged


def test_a_charitys_statement_of_activities_places_its_balance_sheet_too():
    texts = [OTHER] * 40
    texts[8] = f"Consolidated Statement of Financial Activities\nTotal income\n{FIGURES}"
    texts[9], texts[30] = f"Balance sheet\n{SHEET}", f"Balance sheet\n{FIGURES}\n{SHEET}"
    assert choose(texts)["bs"][0] == 9


def test_a_parents_group_accounts_attached_at_the_back_dont_make_it_a_group():
    # as in 00876412's 2025 filing
    texts = [OTHER] * 90
    texts[15], texts[17] = INCOME.replace("Consolidated income", "Income"), f"Balance sheet\n{SHEET}"
    texts[82], texts[84] = INCOME, f"Consolidated balance sheets\n{FIGURES}"
    chosen = choose(texts)
    assert chosen["bs"] == [17, [84, None, True]] and chosen["pl"] == [15, [82, None, True]]


def test_a_detailed_profit_and_loss_account_doesnt_say_where_the_balance_sheet_is():
    # as in 06861426's 2024 filing: more figures than the real statement, printed at the end
    texts = [OTHER] * 40
    texts[11], texts[12] = INCOME.replace("Consolidated income", "Income"), f"Balance sheet\n{SHEET}"
    texts[23] = INCOME.replace("Consolidated income statement", f"Detailed profit and loss account\n{FIGURES}")
    assert choose(texts, group=True)["bs"] == [12]


def test_a_margin_naming_another_statement_doesnt_make_the_charitys_sheet_the_groups():
    # as in 04178503's 2026 filing
    margin = "Balance Sheet\n31 March 2026\nConsolidated\nStatement\nof Financial\nActivities"
    assert page_owner("Balance Sheet", f"{margin}\n{FIGURES}\nFunds of the Charity:\nTotal funds 7,594") == "company"
    assert page_owner("Balance Sheet", f"{margin}\n{FIGURES}\nFunds of the Group:\nTotal funds 8,063") == "group"
    assert page_owner("Balance Sheet", f"{margin}\n{FIGURES}") is None


COLUMNS = (1200, 1500, 1800, 2100)


def interleaved(owners, years, stepped=False):
    """Net assets under a group and a company column for each year. `stepped`: last year's
    years are printed a line higher than this year's, as in 05976748's 2025 filing."""
    def at(y, cells):
        return [Word(t, x - 40, y, x + 40, y + 30, 90.0) for t, x in zip(cells, COLUMNS, strict=True) if t]
    words = at(200, owners)
    words += at(240, ["", "", *years[2:]]) + at(280, [*years[:2], "", ""]) if stepped else at(260, years)
    words += at(320, ["£000"] * 4)
    for n, label in enumerate(("Intangible", "Debtors", "Cash", "Creditors")):
        y = 400 + 50 * n
        words += [Word(label, 100, y, 260, y + 30, 90.0)] + at(y, [f"{k}{n},000" for k in (5, 4, 3, 2)])
    words += [Word("Net", 100, 700, 160, 730, 90.0), Word("assets", 170, 700, 280, 730, 90.0)]
    return words + at(700, ["57,203", "50,659", "39,077", "32,364"])


@pytest.mark.parametrize("stepped", [False, True])
def test_a_group_and_a_company_column_for_each_year(stepped):
    table = parse_table(interleaved(["Group", "Company"] * 2, ["2025", "2025", "2024", "2024"], stepped), 2400, 3000)
    row = pick(table, "net_assets")[0]
    by_year = {}
    for column, value in sorted(row.values.items()):
        by_year.setdefault(table.columns[column][1], value[0])
    assert by_year == {"cur": 57203, "prior": 39077} and not table.unsure


def test_the_companys_column_on_the_left_is_never_checked():
    table = parse_table(interleaved(["Company", "Group"] * 2, ["2025", "2025", "2024", "2024"]), 2400, 3000)
    assert table.unsure
