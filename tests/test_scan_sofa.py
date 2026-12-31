"""A charity's Statement of Financial Activities: fund columns beside a Total column for each
year, income and expenditure sections, sometimes on one half of a sideways page. Invented
figures and words."""

from datetime import date

import pytest
from PIL import Image

from informant.llm.accounts import extract_accounts
from informant.schema import CompanyProfile, FinancialPeriod
from informant.sectors import headline
from informant.sources import scan_backfill
from informant.sources.scan_backfill import combine, read_filing
from informant.sources.scan_ocr import Word, choose
from informant.sources.scan_sofa import parse_sofa
from informant.sources.scan_table import figures_from

# right edges: note, unrestricted, restricted, total this year, total last year
NOTE, FREE, TIED, TOTAL, LAST = 800, 1200, 1500, 1850, 2150


def w(text, x1, y, width=None):
    width = width or 18 * len(text)
    return Word(text, x1 - width, y, x1, y + 30, 90.0)


def label(text, y):
    out, x = [], 100
    for part in text.split():
        out.append(Word(part, x, y, x + 16 * len(part), y + 30, 90.0))
        x += 16 * len(part) + 14
    return out


def row(text, y, *cells, note=None):
    words = label(text, y) + [w(t, x, y) for t, x in zip(cells, (FREE, TIED, TOTAL, LAST), strict=True) if t]
    return words + ([w(note, NOTE, y)] if note else [])


def headings(total="Total"):
    words = [w("Unrestricted", FREE, 100), w("Restricted", TIED, 100), w(total, TOTAL, 100), w(total, LAST, 100)]
    words += [w("funds", FREE, 140), w("funds", TIED, 140)]
    words += [w("2025", TOTAL, 180), w("2024", LAST, 180)]
    return words + [w("£", x, 220, 20) for x in (FREE, TIED, TOTAL, LAST)]


def statement(net="Net (expenditure)/income for the year", total_in=("Total", "1,300,000"), heads=None):
    words = list(headings() if heads is None else heads)
    words += label("Income and endowments from:", 300)
    words += row("Donations and legacies", 350, "600,000", "200,000", "800,000", "700,000", note="2")
    words += row("Charitable activities", 400, "500,000", "-", "500,000", "450,000", note="3")
    words += row(total_in[0], 450, "1,100,000", "200,000", total_in[1], "1,150,000")
    words += label("Expenditure on:", 550)
    words += row("Raising funds", 600, "150,000", "-", "150,000", "140,000", note="4")
    words += row("Charitable activities", 650, "1,000,000", "250,000", "1,250,000", "900,000", note="5")
    words += row("Total", 700, "1,150,000", "250,000", "1,400,000", "1,040,000")
    words += row("Net gains on investments", 750, "20,000", "-", "20,000", "10,000")
    words += row(net, 800, "(30,000)", "(50,000)", "(80,000)", "120,000")
    words += row("Total funds brought forward", 850, "900,000", "300,000", "1,200,000", "1,080,000")
    words += row("Total funds carried forward", 900, "870,000", "250,000", "1,120,000", "1,200,000")
    return words


def figures(words):
    table = parse_sofa(words, 2400, 3000)
    return figures_from({"sofa": table}) if table else {}


def values(words):
    return {key: f.value for key, f in figures(words).items()}


WANTED = {("charity_income", "cur"): 1_300_000, ("charity_income", "prior"): 1_150_000,
          ("charity_net_income", "cur"): -80_000, ("charity_net_income", "prior"): 120_000}


def test_only_the_total_columns_are_read_and_the_arithmetic_checks_them():
    got = figures(statement())
    assert {k: f.value for k, f in got.items()} == WANTED  # not the funds, nor "funds carried forward"
    assert all(row.label for row in parse_sofa(statement(), 2400, 3000).rows)  # the years aren't a row
    for f in got.values():
        assert not f.failed and not f.unsure
        assert "income - expenditure = net income" in f.checks
    assert "fund columns add up to the total" in got[("charity_income", "cur")].checks


@pytest.mark.parametrize("total_in", [("Total income and endowments", "1,300,000"), ("", "1,300,000"),
                                      ("Total incoming resources", "1,300,000")])
def test_the_income_total_under_its_usual_names(total_in):
    assert values(statement(total_in=total_in)) == WANTED


def test_a_misread_total_fails_the_fund_columns():
    got = figures(statement(total_in=("Total", "1,800,000")))
    f = got[("charity_income", "cur")]
    assert "fund columns don't add up to the total" in f.failed


def split_from_its_label(words, y, by=25):
    """A skewed scan: one line's figures come out on their own, just below its label."""
    return [Word(x.text, x.x0, x.y0 + by, x.x1, x.y1 + by, x.conf) if x.y0 == y and x.x0 > 800 else x
            for x in words]


def test_figures_split_from_their_label_are_not_taken_for_the_total():
    words = split_from_its_label(statement(total_in=("Total income", "1,300,000")), 350)
    assert values(words) == WANTED
    # nor when they are the expenditure section's first line
    assert values(split_from_its_label(statement(), 600)) == WANTED


def test_an_unlabelled_line_after_a_labelled_total_is_not_the_total_too():
    words = split_from_its_label(statement(), 750)  # investment gains, below total expenditure
    rows = parse_sofa(words, 2400, 3000).rows
    assert [r.label for r in rows].count("Total expenditure") == 1


def test_a_comma_read_as_a_semicolon():
    words = [w("(80;000)", TOTAL, 800) if x.text == "(80,000)" else x for x in statement()]
    assert values(words) == WANTED


def test_without_a_total_heading_nothing_is_read():
    assert values(statement(heads=headings("Funds"))) == {}


def test_a_line_labelled_net_expenditure_printed_without_brackets_is_a_deficit():
    words = [x for x in statement(net="Net expenditure for the year") if x.text != "(80,000)"]
    words.append(w("80,000", TOTAL, 800))
    assert values(words)[("charity_net_income", "cur")] == -80_000


def test_one_total_column_with_last_years_beside_it():
    heads = [w("Unrestricted", FREE, 100), w("Restricted", TIED, 100), w("Total", TOTAL, 100),
             w("2025", TOTAL, 180), w("2024", LAST, 180), w("£", TOTAL, 220, 20)]
    assert values(statement(heads=heads)) == WANTED


# --- finding the page, and reading it in place of a profit and loss account ----------------------

FIGURES = " ".join(f"{n},000" for n in range(10, 30))


def page(title):
    return f"An Example Charity\n{title}\nTotal income {FIGURES}"


def test_the_statement_is_found():
    texts = [page("Statement of Financial Activities (incorporating an income and expenditure account)")]
    assert choose(texts)["sofa"] == [0]


def test_the_statement_is_found_when_the_heading_loses_its_last_letters():
    assert choose([page("Statement of financial acti")])["sofa"] == [0]


def test_in_group_accounts_only_the_consolidated_statement():
    texts = [page("Charity Statement of Financial Activities"),
             page("Consolidated Statement of Financial Activities")]
    assert choose(texts)["sofa"] == [1]
    # the same as two halves of a sideways page
    assert choose(texts, units=[(5, 0), (5, 1)])["sofa"] == [[5, 1, False]]
    # the charity's own is never a fallback
    texts[1] = page("Consolidated Balance Sheet")
    assert choose(texts)["sofa"] == []


def test_a_charity_called_a_trust_keeps_its_group_statement():
    texts = [page("Example Trust Statement of Financial Activities"), page("Consolidated Balance Sheet")]
    assert choose(texts)["sofa"] == [0]
    assert choose(texts, units=[(5, 0), (5, 1)])["sofa"] == [[5, 0, False]]


def test_no_profit_and_loss_page_is_read_for_a_charity():
    texts = [page("Income and Expenditure Account: statement of total income"),
             page("Charity Statement of Financial Activities"), page("Consolidated Balance Sheet")]
    chosen = choose(texts)
    assert chosen["pl"] == [] and chosen["sofa"] == []


def test_two_unlabelled_statements_in_group_accounts_are_unsure():
    texts = [page("Statement of Financial Activities"), page("Statement of Financial Activities"),
             page("Consolidated Balance Sheet")]
    assert [ref[2] for ref in choose(texts)["sofa"]] == [True, True]


def test_last_years_statement_on_its_own_is_not_read():
    assert choose([page("Statement of Financial Activities - prior year comparative")])["sofa"] == []


class Pdf:
    def __len__(self):
        return 30

    def image(self, number, side=None):
        return Image.new("L", (2400, 3000), 255)


def test_a_charitys_filing_gives_no_turnover_or_profit_before_tax(monkeypatch):
    asked = []

    def words(img, psm):
        asked.append(psm)
        return statement()

    monkeypatch.setattr(scan_backfill, "tesseract_words", words)
    got = read_filing(Pdf(), {"pl": [4], "sofa": [[7, 0, False]], "bs": [], "cf": []}, "tess4")
    names = {key.split("/")[0] for key in got["readings"]}
    assert names == {"charity_income", "charity_net_income"} and len(asked) == 1  # "pl" never opened
    assert got["readings"]["charity_income/cur"]["page"] == 8

    periods, _ = combine([{"made_up": date(2025, 12, 31), "filed_on": None, "url": "u", **got}])
    assert periods[0]["charity_income"] == 1_300_000 and periods[0]["charity_net_income"] == -80_000
    assert periods[0]["unverified"] == []


# --- showing it ----------------------------------------------------------------------------------


def test_a_charitys_figures_are_never_shown_as_turnover_or_profit():
    profile = CompanyProfile.model_validate({
        "query": "example", "identity": {"name": "An Example Charity", "company_number": "00000000"},
        "financials": {"periods": [
            {"period_end": "2025-12-31", "method": "ocr", "charity_income": 1_300_000,
             "charity_net_income": -80_000, "net_assets": 5},
            # read from a PDF by something that took income for turnover
            {"period_end": "2024-12-31", "method": "annual_report", "turnover": 1_150_000,
             "profit_before_tax": 120_000, "unverified": ["turnover"],
             "from_pages": ["turnover", "profit_before_tax"]},
        ]},
    })
    assert profile.charity
    older = profile.financials.periods[1]
    assert older.turnover is None and older.profit_before_tax is None
    assert older.unverified == older.from_pages == []
    labels = [text for _, text in headline(profile.sector, profile.financials.periods)]
    assert labels == ["Charity income", "Net income/(spending)", "Net assets", "Cash"]


def test_other_companies_keep_their_headline():
    periods = [FinancialPeriod(period_end=date(2025, 12, 31), turnover=1)]
    assert [name for name, _ in headline(None, periods)] == ["turnover", "profit_loss", "net_assets", "cash"]


def test_the_models_turnover_is_not_kept_for_a_charity():
    class Page:
        number, topics = 1, ["income_statement"]
        text = "Consolidated Statement of Financial Activities\nTotal income 1,300,000 net assets 5,000"

    class Done:
        model, notes = "m", []

        def __init__(self, data):
            self.data = data

    def complete(prompt, message, schema):
        if "years" not in schema.model_fields:
            return Done(None)
        year = schema.model_fields["years"].annotation.__args__[0]
        blank = {name: "" for name in year.model_fields}
        blank.update(period_end="2025-12-31", unit="units", currency="GBP",
                     turnover="1,300,000", net_assets="5,000")
        return Done(schema(years=[year(**blank)]))

    got = extract_accounts("An Example Charity", [Page()], date(2025, 12, 31), complete)
    assert got.periods == [{"period_end": "2025-12-31", "currency": "GBP", "net_assets": 5000}]


# --- "net movement in funds before other recognised gains", where there is no net income line ------

MOVEMENT = "Net movement in funds before other recognised gains"


def net_values(words):
    return {year: v for (name, year), v in values(words).items() if name == "charity_net_income"}


def without(words, y):
    return [x for x in words if x.y0 != y]


@pytest.mark.parametrize("line", [MOVEMENT, MOVEMENT + " and losses", "Net movement in funds before other gains/(losses)"])
def test_net_movement_before_other_gains_is_read_as_net_income(line):
    got = figures(statement(net=line))
    assert {k: f.value for k, f in got.items()} == WANTED
    assert "income - expenditure = net income" in got[("charity_net_income", "cur")].checks


@pytest.mark.parametrize("line", ["Net movement in funds", "Net movement in funds before transfers"])
def test_plain_net_movement_in_funds_is_not_used(line):
    assert net_values(statement(net=line)) == {}


def test_a_net_income_line_comes_before_the_movement_line():
    words = statement() + row(MOVEMENT, 820, "1", "1", "(11,111)", "22,222")
    assert net_values(words) == {"cur": -80_000, "prior": 120_000}


def test_a_movement_line_that_does_not_add_up_is_dropped():
    words = [w("(75,000)", TOTAL, 800) if x.text == "(80,000)" else x for x in statement(net=MOVEMENT)]
    assert net_values(words) == {"prior": 120_000}  # each year is checked on its own


def test_a_movement_line_without_the_gains_above_it_is_not_net_income():
    words = [w(t, x, 800) for t, x in (("(100,000)", TOTAL), ("110,000", LAST))]
    words += [x for x in statement(net=MOVEMENT) if not (x.y0 == 800 and x.x1 in (TOTAL, LAST))]
    assert net_values(words) == {}


def test_a_movement_line_above_the_investment_gains_is_not_net_income():
    words = without(statement(net=MOVEMENT), 750)
    words = [x for x in words if not (x.y0 == 800 and x.x1 in (TOTAL, LAST))]
    words += [w("(100,000)", TOTAL, 800), w("110,000", LAST, 800)]
    assert net_values(words) == {"cur": -100_000, "prior": 110_000}  # there are no gains at all
    words += row("Net gains on investments", 830, "20,000", "-", "20,000", "10,000")
    assert net_values(words) == {}


# --- "net income before ..." lines, where there is no plain net income line -------------------------

BEFORE_GAINS = "Net (expenditure)/income before gains/(losses) on investments"
OTHER_GAINS = "Net incoming resources before other recognised gains"
WITHOUT_GAINS = {"cur": -100_000, "prior": 110_000}


def before_line(line, gains=("20,000", "-", "20,000", "10,000"), label="Net gains on investments"):
    """No gains above the net line, which is income less expenditure; `gains` printed below it."""
    words = without(without(without(statement(net=line), 750), 850), 900)  # room for the lines below
    words = [x for x in words if not (x.y0 == 800 and x.x1 in (TOTAL, LAST))]
    words += [w("(100,000)", TOTAL, 800), w("110,000", LAST, 800)]
    return words + (row(label, 860, *gains) if gains else [])


@pytest.mark.parametrize("line", [BEFORE_GAINS, OTHER_GAINS, "Net expenditure before investment gains",
                                  "Net income/(expenditure) before transfers and investment gains",
                                  "Net income/(expenditure) before"])
def test_a_line_before_the_investment_gains_is_not_net_income(line):
    assert net_values(before_line(line)) == {}


@pytest.mark.parametrize("label", ["Losses on investment assets", "Unrealised gains",
                                   "Revaluation of investments", "Change in market value of investments"])
def test_investment_gains_under_their_other_names(label):
    assert net_values(before_line(BEFORE_GAINS, label=label)) == {}


@pytest.mark.parametrize("gains", [None, ("-", "-", "-", "-")])
def test_a_line_before_gains_is_shown_when_there_are_none(gains):
    assert net_values(before_line(BEFORE_GAINS, gains)) == WITHOUT_GAINS


def test_each_years_gains_are_looked_at_separately():
    words = before_line(BEFORE_GAINS, ("20,000", "-", "20,000", "-"))
    assert net_values(words) == {"prior": 110_000}


def test_a_line_before_gains_is_shown_when_they_are_counted_above_it():
    assert net_values(statement(net=OTHER_GAINS)) == {"cur": -80_000, "prior": 120_000}


def test_a_revaluation_of_fixed_assets_below_is_not_an_investment_gain():
    words = before_line(OTHER_GAINS, label="Gains on revaluation of fixed assets")
    assert net_values(words) == WITHOUT_GAINS


def test_a_line_before_tax_is_shown_whatever_is_below_it():
    assert net_values(before_line("Net income/(expenditure) before tax")) == WITHOUT_GAINS


TRANSFERS = "Net incoming resources before transfers"


@pytest.mark.parametrize("line", [TRANSFERS, "Net (outgoing)/incoming resources before transfers",
                                  "Net income/(expenditure) before transfers",
                                  "Net income/(expenditure) before tax and transfers"])
def test_a_line_before_transfers_with_investment_gains_below_is_not_net_income(line):
    assert net_values(before_line(line, label="Gains/(losses) on investment assets")) == {}


@pytest.mark.parametrize("gains", [None, ("-", "-", "-", "-")])
def test_a_line_before_transfers_is_shown_when_there_are_no_gains(gains):
    assert net_values(before_line(TRANSFERS, gains)) == WITHOUT_GAINS


def test_a_line_before_transfers_is_shown_when_the_gains_are_counted_above_it():
    assert net_values(statement(net=TRANSFERS)) == {"cur": -80_000, "prior": 120_000}


def test_the_pre_2015_layout():
    """Net before transfers, the transfers, then other recognised gains and the movement in funds."""
    words = before_line(TRANSFERS, gains=None)
    words += row("Transfers between funds", 860, "5,000", "(5,000)", "-", "-")
    words += row("Gains on revaluation of fixed assets", 890, "7,000", "-", "7,000", "3,000")
    assert net_values(words) == WITHOUT_GAINS
    words += row("Gains/(losses) on investment assets", 920, "20,000", "-", "20,000", "10,000")
    words += row("Net movement in funds", 950, "", "", "(73,000)", "123,000")
    assert net_values(words) == {}


def test_a_net_income_line_after_the_gains_is_used_instead():
    words = before_line(BEFORE_GAINS) + row("Net income/(expenditure)", 960, "", "", "(80,000)", "120,000")
    assert net_values(words) == {"cur": -80_000, "prior": 120_000}


@pytest.mark.parametrize("gains, prior", [("10,000", 120_000), ("-", 110_000)])
def test_a_movement_line_after_the_gains_is_used_instead(gains, prior):
    words = before_line(BEFORE_GAINS, ("20,000", "-", "20,000", gains))
    words += row(MOVEMENT, 960, "", "", "(80,000)", f"{prior:,}")
    assert net_values(words) == {"cur": -80_000, "prior": prior}


def test_gains_whose_figures_are_split_from_their_label_still_count():
    assert net_values(split_from_its_label(before_line(BEFORE_GAINS), 860, by=45)) == {}
