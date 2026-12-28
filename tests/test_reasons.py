"""Why results changed: the checks, the cache and the printout. All page texts are invented,
and the Claude call is faked."""

from datetime import date

from informant import pipeline
from informant.cache import AccountsCache
from informant.cli.render import _print_registry
from informant.llm.backends.base import Completion
from informant.llm.reasons import ExtractedReason, ReasonsExtraction, check_reasons, find_quote, metric_of
from informant.schema import CompanyProfile, FinancialPeriod, Financials, Identity, ScannedFiling
from informant.sources import reasons as reasons_source
from informant.sources.accounts_pdf import PdfPage, narrative_pages
from informant.sources.scan_backfill import Filing

YEAR = date(2025, 3, 31)
URL = "https://example.test/accounts.pdf"
PAGE_4 = ("Strategic report\nTurnover increased from £10.0m to £12.0m because we opened two new de-\n"
          "pots in the north and won a large contract.\nAdjusted operating profit fell as steel prices "
          "rose sharply during the year.")
PAGES = [(3, "Contents and other things"), (4, PAGE_4), (5, "Directors' report")]
DEPOTS = "Turnover increased from £10.0m to £12.0m because we opened two new depots in the north"
STEEL = "Adjusted operating profit fell as steel prices rose sharply during the year."


def record(**changes) -> ExtractedReason:
    values = {"year_end": "2025-03-31", "measure": "turnover", "direction": "up", "from_value": "£10.0m",
              "to_value": "£12.0m", "reason": "Two new depots were opened.", "cause": "company",
              "quote": DEPOTS} | changes
    return ExtractedReason(**values)


def check(*records, periods=()):
    return check_reasons(list(records), PAGES, YEAR, URL, list(periods))


# --- verification --------------------------------------------------------------------------


def test_a_quote_in_the_text_is_kept_with_the_page_it_matched():
    result = check(record())
    (d,) = result.drivers
    assert result.dropped == []
    assert (d.citations[0].page, d.citations[0].verified, d.metrics) == (4, True, ["turnover"])
    assert (d.from_value, d.to_value, d.verified) == ("£10.0m", "£12.0m", True)


def test_ocr_slips_are_allowed_but_not_a_different_sentence():
    slipped = DEPOTS.replace("opened", "0pened").replace("north", "nortb")
    assert find_quote(slipped, PAGES)[0] == 4
    assert check(record(quote="Turnover increased because customers bought far more widgets")).drivers == []


def test_a_quote_running_onto_the_next_page_takes_the_first_page():
    pages = [(7, "Sales were lower because the"), (8, "warehouse was closed for repairs in June.")]
    assert find_quote("lower because the warehouse was closed for repairs", pages)[0] == 7


def test_a_short_quote_proves_nothing():
    assert check(record(quote="two new depots")).drivers == []


def test_every_number_in_the_reason_must_be_in_the_quote():
    result = check(record(reason="Turnover grew by 20% after 2 depots opened."))
    assert result.drivers == [] and "number that isn't in its quote" in result.dropped[0]


def test_a_number_the_model_changed_in_the_quote_does_not_pass_the_fuzzy_match():
    altered = DEPOTS.replace("£12.0m", "£18.0m")
    result = check(record(quote=altered, reason="Turnover reached £18.0m with new depots."))
    assert result.drivers == [] and "isn't on the page" in result.dropped[0]


def test_figures_not_printed_in_the_accounts_are_blanked():
    (d,) = check(record(from_value="£9.1m")).drivers
    assert d.from_value is None and d.to_value == "£12.0m"


def test_years_these_accounts_do_not_cover_are_dropped():
    assert check(record(year_end="2019-03-31")).drivers == []
    assert check(record(year_end="2024-03-31")).drivers[0].period_end == date(2024, 3, 31)
    assert check(record(year_end="29 March 2025")).drivers[0].period_end == YEAR  # 52/53 weeks


# --- which figure was explained ------------------------------------------------------------


def test_only_the_statutory_measure_attaches_to_a_charted_figure():
    assert metric_of("Group turnover") == metric_of("Revenue") == "turnover"
    assert metric_of("Loss before taxation") == "profit_before_tax"
    assert metric_of("total income") == "total_income"
    for other in ("adjusted operating profit (Food)", "like-for-like sales", "turnover including joint ventures",
                  "underlying profit before tax", "EBITDA"):
        assert metric_of(other) is None, other
    (d,) = check(record(measure="adjusted operating profit", direction="down", quote=STEEL, cause="outside",
                        from_value="", to_value="", reason="Steel prices rose.")).drivers
    assert d.metrics == [] and d.measure == "adjusted operating profit"


def test_same_name_but_another_figure_is_not_attached():
    exact = FinancialPeriod(period_end=YEAR, turnover=8_000_000)
    assert check(record(), periods=[exact]).drivers[0].metrics == []
    rounded = FinancialPeriod(period_end=YEAR, turnover=12_040_000)
    assert check(record(), periods=[rounded]).drivers[0].metrics == ["turnover"]


# --- reading the filings, and the cache ----------------------------------------------------


class FakeClaude:
    def __init__(self, *records, fail=False):
        self.records, self.fail, self.calls = list(records), fail, 0

    def __call__(self, system, user, schema):
        self.calls += 1
        assert "=== PAGE 4" in user
        if self.fail:
            return Completion(None, "claude_code/test", ["usage limit reached"])
        return Completion(schema(reasons=self.records), "claude_code/test")


def fake_reader(monkeypatch) -> list[str]:
    """Stands in for download and OCR; returns the list of documents read."""
    read: list[str] = []

    def narrative(data, *, cache=None, cache_key="", progress=None):
        read.append(cache_key)
        return [PdfPage(n, t, ["narrative"]) for n, t in PAGES], [], "ocr"

    monkeypatch.setattr(reasons_source, "narrative_document", narrative)
    return read


def filing(made_up=YEAR, key="doc-2025") -> Filing:
    return Filing(made_up, None, f"{URL}#{key}", key, lambda: b"%PDF")


def test_no_reason_is_a_normal_answer(monkeypatch):
    fake_reader(monkeypatch)
    drivers, read, notes = reasons_source.read_reasons([filing()], "Example Ltd", FakeClaude())
    assert drivers == [] and notes == []
    assert (read[0].period_end, read[0].dropped, read[0].method) == (YEAR, 0, "ocr")


def test_each_document_is_read_and_asked_about_once(monkeypatch, tmp_path):
    read = fake_reader(monkeypatch)
    cache = AccountsCache(tmp_path)
    claude = FakeClaude(record(), record(reason="Sales of 99 widgets.", quote=STEEL))
    first = reasons_source.read_reasons([filing()], "Example Ltd", claude, cache=cache)
    again = reasons_source.read_reasons([filing()], "Example Ltd", claude, cache=cache)
    assert claude.calls == 1 and read == ["doc-2025"]
    assert first == again  # the checks run again on the cached records
    assert len(first[0]) == 1 and first[1][0].dropped == 1 and "failed a check" in first[2][-1]


def test_a_failed_call_keeps_the_page_text_and_is_tried_again(monkeypatch, tmp_path):
    read = fake_reader(monkeypatch)
    cache = AccountsCache(tmp_path)
    failed = reasons_source.read_reasons([filing()], "Example Ltd", FakeClaude(fail=True), cache=cache)
    assert failed[0] == [] and failed[1] == [] and "usage limit" in failed[2][0]
    drivers, _, _ = reasons_source.read_reasons([filing()], "Example Ltd", FakeClaude(record()), cache=cache)
    assert len(drivers) == 1 and read == ["doc-2025"]


def test_a_years_own_accounts_beat_a_later_look_back(monkeypatch):
    fake_reader(monkeypatch)
    own = record(year_end="2024-03-31", reason="Said at the time.")
    later = record(year_end="2024-03-31", reason="Said a year later.")
    answers = iter([[later], [own]])

    def claude(system, user, schema):
        return Completion(schema(reasons=next(answers)), "claude_code/test")

    drivers, _, _ = reasons_source.read_reasons(
        [filing(), filing(date(2024, 3, 31), "doc-2024")], "Example Ltd", claude)
    assert [d.explanation for d in drivers] == ["Said at the time."]


def test_one_unreadable_filing_does_not_lose_the_rest(monkeypatch):
    fake_reader(monkeypatch)

    def broken():
        raise OSError("damaged")

    bad = Filing(date(2024, 3, 31), None, URL, "bad", broken)
    drivers, read, notes = reasons_source.read_reasons([filing(), bad], "Example Ltd", FakeClaude(record()))
    assert len(drivers) == 1 and len(read) == 1 and "damaged" in notes[0]


# --- the lookup, the saved profile and the printout ----------------------------------------


def scanned_profile() -> CompanyProfile:
    fin = Financials(periods=[FinancialPeriod(period_end=YEAR, turnover=12_000_000)])
    fin._scanned = [ScannedFiling(YEAR, None, URL, "doc-2025"),
                    ScannedFiling(date(2024, 3, 31), None, URL + "#old", "doc-2024")]
    return CompanyProfile(query="x", identity=Identity(name="Example Ltd", company_number="00000001"),
                          financials=fin)


def test_the_lookup_records_reasons_and_prints_the_years_without_any(monkeypatch, capsys):
    fake_reader(monkeypatch)
    claude = FakeClaude()
    answers = iter([[record(), record(measure="adjusted operating profit [bold]", direction="down",
                                      quote=STEEL, cause="outside", from_value="", to_value="",
                                      reason="Steel prices rose.")], []])

    def complete(system, user, schema):
        claude.records = next(answers)
        return claude(system, user, schema)

    monkeypatch.setattr(pipeline, "make_complete", lambda cache=None: (complete, "claude_code"))
    monkeypatch.setenv("COMPANIES_HOUSE_API_KEY", "test-key")
    monkeypatch.setattr(pipeline.CompaniesHouseClient, "document_content", lambda *a, **k: b"%PDF")
    profile = scanned_profile()
    pipeline.research_reasons(profile)
    assert profile.financials.notes == []
    assert claude.calls == 2 and len(profile.financials.drivers) == 2
    loaded = CompanyProfile.model_validate_json(profile.to_json())
    _print_registry(loaded)
    out = " ".join(capsys.readouterr().out.split())  # undo the terminal's line wrapping
    assert "2024-03-31: the accounts give no reason" in out
    assert "Turnover up £10.0m -> £12.0m: Two new depots were opened. [company]" in out
    assert '"adjusted operating profit [bold]" (the company\'s own measure) down' in out
    assert "outside causes only" in out and "p.4:" in out


def test_a_local_model_is_not_asked(monkeypatch):
    monkeypatch.setattr(pipeline, "make_complete", lambda cache=None: (None, "ollama"))
    profile = scanned_profile()
    pipeline.research_reasons(profile)
    assert profile.financials.accounts_read == [] and "needs Claude" in profile.financials.notes[0]


def test_profiles_saved_before_reasons_still_load():
    old = scanned_profile().model_dump(mode="json")
    del old["financials"]["drivers"], old["financials"]["accounts_read"]
    assert CompanyProfile.model_validate(old).financials.drivers == []


def test_the_schema_asks_for_every_part_of_a_record():
    fields = ReasonsExtraction.model_json_schema()["$defs"]["ExtractedReason"]["properties"]
    assert {"year_end", "measure", "direction", "from_value", "to_value", "reason", "cause", "quote"} == set(fields)


# --- long reports --------------------------------------------------------------------------


def test_a_long_report_also_keeps_the_chairmans_statement():
    filler = "We made more widgets."
    texts = ["Cover", "Chairman's statement\nSales rose.", filler, "Directors' report\nx"]
    texts += [filler] * 30
    texts += ["Strategic report\nOur business.", "approved by the board and signed on its behalf"]
    texts += [filler] * 10
    texts += ["Independent auditor's report\nWe have audited the accounts."]
    pages, _ = narrative_pages(texts)
    assert [p.number for p in pages] == [2, 3, 35, 36]


def test_a_long_report_with_no_strategic_heading_stops_where_the_report_was_approved():
    texts = ["Our year."] * 30 + ["The Strategic Report was approved by the Board."] + ["Governance"] * 20
    texts += ["Independent auditor's report\nWe have audited the accounts."]
    pages, notes = narrative_pages(texts)
    assert [p.number for p in pages] == list(range(1, 32)) and notes == []
