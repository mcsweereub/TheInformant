"""Which reasons are worth keeping: praise, aims and repeated sentences go or sink, real causes
stay. All companies and texts are invented."""

from datetime import date

import pytest

from informant.cache import AccountsCache
from informant.llm.backends.base import Completion
from informant.llm.parent_reasons import PARENT_PROMPT
from informant.llm.reasons import (
    CONNECTS_RULE,
    REASONS_PROMPT,
    ExtractedReason,
    check_reasons,
    drop_boilerplate,
    weakness,
)
from informant.schema import Citation, Driver, FinancialPeriod
from informant.sources import reasons as reasons_source
from informant.sources.accounts_pdf import PdfPage
from informant.sources.scan_backfill import Filing

YEAR, BEFORE = date(2025, 3, 31), date(2024, 3, 31)

PRAISE = ("An essential part of the success of the brand is our investment in product quality "
          "and new product development.")
AIM = "Our long-term objective is to deliver sustainable growth in value for our shareholders."
MARKET = "The bakery market remains highly competitive and consumers are cautious."
STRONG = [
    ("outside", "Gross margin fell as flour and energy prices rose sharply during the year."),
    ("calendar", "The year to March 2025 was a 53-week year."),
    ("company", "Turnover increased because we sold more loaves and opened six shops."),
    ("company", "Operating profit improved as a result of better margins."),
    ("perimeter", "The company bought Example Pies Limited in May."),
    ("outside", "Staff costs went up following the change to employers' National Insurance."),
    ("outside", "New packaging legislation added to our costs."),
]


def driver(quote: str, year: date = YEAR, *, cause: str = "company", source: str | None = None,
           from_value: str | None = None, to_value: str | None = None,
           metrics: list[str] | None = None) -> Driver:
    return Driver(period_end=year, metrics=metrics or [], measure="volume growth", direction="up",
                  from_value=from_value, to_value=to_value, explanation="x", cause=cause,
                  citations=[Citation(source=source or f"https://example.test/{year}", quote=quote)])


def test_both_prompts_carry_the_rule():
    assert CONNECTS_RULE in REASONS_PROMPT and CONNECTS_RULE in PARENT_PROMPT


@pytest.mark.parametrize("cause, quote", STRONG)
def test_real_causes_survive(cause, quote):
    record = ExtractedReason(year_end="2025-03-31", measure="turnover", direction="up",
                             reason="Something happened.", cause=cause, quote=quote)
    result = check_reasons([record], [(1, quote)], YEAR, "u", [])
    assert result.dropped == [] and len(result.drivers) == 1


def test_an_aim_is_not_a_reason():
    record = ExtractedReason(year_end="2025-03-31", measure="financial performance", direction="up",
                             reason="Long-term objectives.", cause="company", quote=AIM)
    result = check_reasons([record], [(1, AIM)], YEAR, "u", [])
    assert result.drivers == [] and "states an aim" in result.dropped[0]


def test_praise_and_market_comment_are_doubtful_not_dropped():
    assert weakness(PRAISE, "company") == weakness(MARKET, "outside") == 2
    assert all(weakness(quote, cause) < 2 for cause, quote in STRONG)


def test_the_same_praise_for_two_years_is_boilerplate():
    kept, gone = drop_boilerplate([driver(PRAISE), driver(PRAISE, BEFORE)])
    assert kept == [] and len(gone) == 2


def test_a_repeated_sentence_stays_for_the_year_whose_figure_it_names():
    quote = "Turnover rose to £12.0m because of our investment in product quality."
    other = driver(quote, BEFORE)
    named = driver(quote, to_value="£12.0m")
    kept, gone = drop_boilerplate([named, other])
    assert kept == [named] and gone == [other]
    accounts = [FinancialPeriod(period_end=YEAR, turnover=12_000_000)]
    by_accounts = driver(quote, metrics=["turnover"])
    assert drop_boilerplate([by_accounts, other], accounts)[0] == [by_accounts]
    accounts[0].unverified = ["turnover"]  # a figure that may be misread proves nothing
    assert drop_boilerplate([by_accounts, other], accounts)[0] == []


def test_two_years_rises_may_be_explained_in_the_same_words():
    quote = "Profit in the period has increased as a result of increased turnover and improved margins."
    now = driver(quote, from_value="£2.0m", to_value="£3.0m")
    before = driver(quote, BEFORE, from_value="£1.0m", to_value="£2.0m")
    assert drop_boilerplate([now, before]) == ([now, before], [])
    unmoved = driver(quote, BEFORE)  # no figures read: nothing shows it is about that year
    assert drop_boilerplate([now, unmoved]) == ([now], [unmoved])
    praise = [driver(PRAISE, year, from_value="1%", to_value="2%") for year in (YEAR, BEFORE)]
    assert drop_boilerplate(praise)[0] == []


def test_one_filing_or_one_year_is_not_repetition():
    look_back = driver(PRAISE, source="https://example.test/later")
    assert drop_boilerplate([driver(PRAISE), look_back])[1] == []
    same_filing = [driver(PRAISE, source="one"), driver(PRAISE, BEFORE, source="one")]
    assert drop_boilerplate(same_filing)[1] == []


def read(monkeypatch, answers: dict[date, list[ExtractedReason]], text: str, **more):
    """read_reasons over one invented page per filing, answering by year."""
    monkeypatch.setattr(reasons_source, "narrative_document",
                        lambda data, **k: ([PdfPage(1, text, ["narrative"])], [], "text"))

    def claude(system, user, schema):
        year = next(y for y in answers if f"made up to: {y.isoformat()}" in user)
        return Completion(schema(reasons=answers[year]), "claude_code/test")

    filings = [Filing(y, None, f"https://example.test/{y}", f"doc-{y}", lambda: b"%PDF")
               for y in answers]
    return reasons_source.read_reasons(filings, "Example Bakery Ltd", claude, **more)


def record(year: date, quote: str, measure: str = "volume growth", cause: str = "company"):
    return ExtractedReason(year_end=year.isoformat(), measure=measure, direction="up",
                           reason="It grew.", cause=cause, quote=quote)


def test_a_lookup_drops_repeated_praise_and_orders_the_doubtful_last(monkeypatch):
    strong = STRONG[2][1]
    text = f"{PRAISE}\n{MARKET}\n{strong}"
    drivers, read_, notes = read(monkeypatch, {
        YEAR: [record(YEAR, MARKET, "sales", "outside"), record(YEAR, PRAISE),
               record(YEAR, strong, "turnover")],
        BEFORE: [record(BEFORE, PRAISE)],
    }, text)
    assert [d.citations[0].quote for d in drivers] == [strong, MARKET]
    assert [r.dropped for r in read_] == [1, 1]
    assert "same words are given for another year" in notes[-1]


def test_a_reason_naming_someone_on_the_register_is_left_out(monkeypatch):
    quote = "Turnover increased because Jane Baker opened six shops."
    drivers, read_, notes = read(monkeypatch, {YEAR: [record(YEAR, quote)]}, quote,
                                 names_person=lambda text: "Jane Baker" in text)
    assert drivers == [] and read_[0].dropped == 1
    assert "names an individual" in notes[-1] and "Jane" not in notes[-1]


def test_a_new_prompt_reuses_the_page_text(monkeypatch, tmp_path):
    cache = AccountsCache(tmp_path)
    cache.put(f"doc-{YEAR}#reasons{reasons_source.SAME_PAGES_AS}",
              {"pages": [[1, STRONG[2][1]]], "notes": [], "method": "ocr", "note_pages": [],
               "records": []})

    def no_ocr(*a, **k):
        raise AssertionError("the pages were read again")

    monkeypatch.setattr(reasons_source, "narrative_document", no_ocr)
    claude = lambda s, u, schema: Completion(schema(reasons=[record(YEAR, STRONG[2][1])]), "t")  # noqa: E731
    filing = Filing(YEAR, None, "u", f"doc-{YEAR}", lambda: b"%PDF")
    drivers, _, notes = reasons_source.read_reasons([filing], "Example Bakery Ltd", claude, cache=cache)
    assert len(drivers) == 1 and notes == []
