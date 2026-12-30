"""Why an overseas parent's results changed, from its annual report.

The report_*.json fixtures are two pages each of real reports (Sodexo in French, Iberdrola in
Spanish, Equinor's scanned Norwegian accounts as OCR read them, December 2026) with what
Claude returned for those pages. The 10-K is invented, because the SEC needs a contact
address. No network and no model call."""

import io
import json
from datetime import date
from pathlib import Path

import httpx
import pytest
import respx

from informant import public_records
from informant.cache import AccountsCache
from informant.cli.render import _print_overseas_parent
from informant.llm.backends.base import Completion
from informant.llm.parent_reasons import ParentExtraction
from informant.schema import (
    CompanyProfile,
    FinancialPeriod,
    GroupDocument,
    GroupYear,
    Identity,
    OverseasParentAccounts,
    ParentRef,
)
from informant.sources import overseas_reasons as source
from informant.sources.esef import has_page_marks

FIXTURES = Path(__file__).parent / "fixtures" / "overseas"
REPORTS = ("sodexo_fr", "iberdrola_es", "equinor_no_scan")
URL = "https://example.test/report.xhtml"


def saved(name):
    return json.loads((FIXTURES / f"report_{name}.json").read_text(encoding="utf-8"))


def section(url=URL, end=date(2025, 12, 31), parent="Example Holding SA", currency="EUR",
            title="Example: annual report (ESEF)"):
    return OverseasParentAccounts(
        status="found", parent=ParentRef(name=parent, country="FR", relation="LEI"),
        matched_name=parent, documents=[GroupDocument(title=title, url=url, period_end=end)],
        years=[GroupYear(parent_name=parent, period_end=end, currency=currency, standard="IFRS")])


def answers(about: dict, records: list, asked: list | None = None):
    def complete(system, user, schema):
        if asked is not None:
            asked.append((system, user))
        return Completion(ParentExtraction(**{**about, "reasons": records}), model="fake")
    return complete


def never(*_):
    raise AssertionError("should not be called")


def xhtml(*pages: str) -> bytes:
    body = "".join('<div class="pf w0">' + "".join(f"<div>{line}</div>" for line in page.splitlines())
                   + "</div>" for page in pages)
    return f'<?xml version="1.0"?><html><body>{body}</body></html>'.encode()


# --- real pages ------------------------------------------------------------------------------


@pytest.mark.parametrize("name", REPORTS)
def test_saved_pages_of_real_reports(name, tmp_path):
    report = saved(name)
    s = section(report["url"], date.fromisoformat(report["period_end"]), report["parent"])
    cache = AccountsCache(tmp_path)
    cache.put(f"{report['url']}#overseasreasons{source.VERSION}:{report['company']}",
              {k: report[k] for k in ("pages", "records", "about", "method")})
    source.read_overseas_reasons(s, report["company"], never, cache=cache, load=never)

    # a few state a number their quote doesn't have, or a year the report doesn't cover
    dropped = {"sodexo_fr": 1, "iberdrola_es": 2, "equinor_no_scan": 0}[name]
    assert s.reasons_read[0].dropped == dropped
    assert len(s.reasons) == len(report["records"]) - dropped
    texts = dict(report["pages"])
    for d in s.reasons:
        assert d.scope == "group"  # none of these quotes names the UK company
        assert d.parent_name == report["parent"] and d.filing_period_end is None
        assert d.citations[0].page in texts and d.citations[0].source == report["url"]
    if report["method"] == "ocr":
        assert not any(d.from_value or d.to_value for d in s.reasons)
        assert any("read from a scan" in n for n in s.notes)
    else:
        assert any(d.from_value and d.to_value for d in s.reasons)


@pytest.mark.parametrize("name", REPORTS)
def test_real_pages_are_recognised_as_explaining_results(name):
    assert all(source.explains(text) for _, text in saved(name)["pages"])


# --- which pages -----------------------------------------------------------------------------

FILLER = "Our people are the heart of everything we do, everywhere in the world.\n" * 40
WHY = "Revenue fell because a large contract ended in May. Operating profit also declined due to it."
NAMED = "Companies in the Europe division include Widget Depots Limited."


def test_a_long_report_is_cut_to_the_pages_that_explain_and_those_naming_the_subsidiary():
    texts = [FILLER] * 200
    texts[150], texts[180] = WHY, NAMED
    chosen, matched = source.choose(texts, ["Widget Depots Limited"], "Acme SA")
    assert matched and chosen == [150, 180]
    chosen, matched = source.choose([FILLER] * 200, ["Nobody Limited"], None)
    assert not matched and chosen[0] == 0 and len(chosen) <= source.MAX_PAGES
    assert sum(len(FILLER) for _ in chosen) <= source.MAX_CHARS


def test_a_short_document_is_sent_whole():
    assert source.choose(["a page", "", "another"], [], None) == ([0, 2], True)


# --- the US management discussion --------------------------------------------------------------

DISCUSSION = ("Net sales decreased because we closed stores. Operating income also fell.\n" * 100)


def ten_k(heading="Item 7.\nManagement’s Discussion and Analysis of Financial Condition") -> str:
    contents = ("Item 7. Management's Discussion and Analysis\n22\n"
                "Item 7A. Quantitative Disclosures\n40")
    return "\n".join([contents, "Item 1. Business", "See Item 7. Management's Discussion below.",
                      "Selling widgets.", heading, DISCUSSION,
                      "Item 7A. Quantitative and Qualitative Disclosures", "Rates.",
                      "Item 8. Financial Statements", "Tables."])


def test_the_10k_discussion_is_cut_out_passing_over_the_contents():
    part = source.discussion(ten_k(), "10-K")
    assert part.startswith("Item 7.") and "closed stores" in part
    assert "Rates." not in part and "Selling widgets." not in part
    assert source.discussion(ten_k("Management review"), "10-K") is None
    assert source.discussion(ten_k(), "20-F") is None


def test_the_20f_operating_review():
    text = "\n".join(["ITEM 5. OPERATING AND FINANCIAL REVIEW AND PROSPECTS", DISCUSSION,
                      "ITEM 6. DIRECTORS, SENIOR MANAGEMENT AND EMPLOYEES", "Board."])
    part = source.discussion(text, "20-F")
    assert "closed stores" in part and "Board." not in part


def test_a_10k_sends_only_the_discussion():
    html = "<html><body>" + "".join(f"<p>{line}</p>" for line in ten_k().splitlines()) + "</body></html>"
    pages, notes, method, sections = source.report_pages(html.encode(), "10-K", [], None, print)
    text = "\n".join(p.text for p in pages)
    assert method == "text" and sections and not notes
    assert "closed stores" in text and "Selling widgets." not in text
    _, notes, _, _ = source.report_pages(xhtml("Selling widgets."), "10-K", [], None, print)
    assert "wasn't found" in notes[0]


def test_page_marks():
    assert has_page_marks(xhtml("a"))
    assert not has_page_marks(b'<html><div class="pfx">a</div></html>')


# --- scans -----------------------------------------------------------------------------------


def test_a_sideways_page_is_turned(monkeypatch):
    import pytesseract
    from PIL import Image

    image = Image.new("L", (100, 200), 255)
    monkeypatch.setattr(pytesseract, "image_to_osd",
                        lambda *_a, **_k: {"rotate": 90, "orientation_conf": 11.0})
    assert source.upright(image).size == (200, 100)
    monkeypatch.setattr(pytesseract, "image_to_osd",
                        lambda *_a, **_k: {"rotate": 90, "orientation_conf": 0.3})
    assert source.upright(image) is image

    def fails(*_a, **_k):
        raise pytesseract.TesseractError(1, "too few characters")

    monkeypatch.setattr(pytesseract, "image_to_osd", fails)
    assert source.upright(image) is image


def test_a_scanned_report_is_read(monkeypatch):
    from PIL import Image

    first, second = Image.new("L", (60, 90), 255), Image.new("L", (90, 60), 255)
    pdf = io.BytesIO()
    first.save(pdf, "PDF", save_all=True, append_images=[second])
    monkeypatch.setattr(source, "tesseract_path", lambda: "tesseract")
    monkeypatch.setattr(source, "upright", lambda im: im)
    monkeypatch.setattr(source, "_ocr", lambda im, width: f"{WHY} {im.width}px")
    monkeypatch.setattr(source, "read_in_columns", lambda im, ocr: ocr(im))
    pages, notes, method, sections = source.report_pages(pdf.getvalue(), None, [], None, lambda _: None)
    assert method == "ocr" and not sections and [p.number for p in pages] == [1, 2]
    assert pages[1].text.endswith("90px")


# --- reading a report ------------------------------------------------------------------------

PAGE = "\n".join(["Acme Holdings SA, report for the year ended 31 December 2025",
                  "Turnover rose from €80m to €90m because demand for widgets grew strongly."])
ABOUT = {"parent_name": "Somebody else", "parent_number": "01234567", "currency": "",
         "accounts_year_end": "2025-12-31"}
RECORD = {"year_end": "2025-12-31", "measure": "turnover", "direction": "up", "from_value": "€80m",
          "to_value": "€90m", "reason": "Demand for widgets grew.", "cause": "outside",
          "quote": PAGE.splitlines()[1], "about": "group"}


def test_the_parent_is_the_matched_one_and_the_currency_comes_from_its_figures(tmp_path):
    s = section(currency="DKK")
    asked = []
    own = [FinancialPeriod(period_end=date(2025, 12, 31), turnover=10),
           FinancialPeriod(period_end=date(2024, 12, 31), turnover=20)]
    cache = AccountsCache(tmp_path)
    source.read_overseas_reasons(s, "Acme UK Limited", answers(ABOUT, [RECORD], asked), cache=cache,
                                 periods=own, load=lambda _: xhtml(PAGE))
    (d,) = s.reasons
    assert (d.parent_name, d.parent_number, d.currency, d.scope) == \
        ("Example Holding SA", None, "DKK", "group")
    assert d.own_direction == "down" and not s.pages_are_sections
    system, user = asked[0]
    assert "never translated" in system
    assert "Subsidiary: Acme UK Limited" in user and "Parent: Example Holding SA" in user
    # read once: no second download or model call
    again = section()
    source.read_overseas_reasons(again, "Acme UK Limited", never, cache=cache, load=never)
    assert [r.measure for r in again.reasons] == ["turnover"]


def test_a_report_without_page_marks_says_its_numbers_are_sections(tmp_path):
    cache = AccountsCache(tmp_path)
    html = ("<html><body>" + "".join(f"<p>{line}</p>" for line in PAGE.splitlines())
            + "</body></html>").encode()
    s = section()
    source.read_overseas_reasons(s, "Acme UK Limited", answers(ABOUT, [RECORD]), cache=cache,
                                 load=lambda _: html)
    again = section()
    source.read_overseas_reasons(again, "Acme UK Limited", never, cache=cache, load=never)
    assert s.pages_are_sections and again.pages_are_sections


def test_a_report_that_cannot_be_read_keeps_the_figures():
    def down(_):
        raise source.ReportError("the download failed (ConnectError)")

    s = section()
    source.read_overseas_reasons(s, "X Limited", never, load=down)
    assert s.years and not s.reasons and not s.reasons_read
    assert "the download failed" in s.notes[0]


def test_forty_f_and_interim_reports_are_not_read():
    s = section(title="Example: annual report on Form 40-F")
    source.read_overseas_reasons(s, "X Limited", never, load=never)
    assert "40-F" in s.notes[0]
    s = section()
    s.documents[0].annual = False
    assert source.newest_report(s) is None
    source.read_overseas_reasons(s, "X Limited", never, load=never)
    assert "no annual report" in s.notes[0]


@respx.mock
def test_download_retries_and_needs_a_contact_for_the_sec(monkeypatch):
    monkeypatch.setattr(source, "RETRY_WAIT", 0)
    route = respx.get(URL)
    route.side_effect = [httpx.ConnectError("dropped"), httpx.Response(200, content=b"report")]
    assert source.download(URL) == b"report"
    route.side_effect = httpx.ConnectError("down")
    with pytest.raises(source.ReportError, match="ConnectError"):
        source.download(URL)
    with pytest.raises(source.ReportError, match="INFORMANT_SEC_CONTACT"):
        source.download("https://www.sec.gov/Archives/x.htm")


# --- the step and the printout -----------------------------------------------------------------


def test_the_step(monkeypatch):
    profile = CompanyProfile(query="x", identity=Identity(name="Acme UK Limited"))
    profile.overseas_parent = section()
    monkeypatch.setattr(public_records, "make_complete",
                        lambda **_: (answers(ABOUT, [RECORD]), "claude_code"))
    monkeypatch.setattr(source, "download", lambda _: xhtml(PAGE))
    monkeypatch.setattr(public_records, "read_overseas_reasons",
                        lambda *a, **k: source.read_overseas_reasons(*a, **k, load=source.download))
    events = []
    public_records.research_overseas_reasons(profile, use_llm=False, progress=events.append)
    assert events[-1].status == "skipped" and not profile.overseas_parent.reasons
    monkeypatch.setenv("INFORMANT_REASONS", "off")
    public_records.research_overseas_reasons(profile, progress=events.append)
    assert events[-1].status == "skipped"
    monkeypatch.delenv("INFORMANT_REASONS")
    public_records.research_overseas_reasons(profile, progress=events.append)
    assert events[-1].status == "done" and len(profile.overseas_parent.reasons) == 1
    assert profile.financials.drivers == [] and profile.financials.parent_drivers == []
    assert CompanyProfile.model_validate_json(profile.to_json()).overseas_parent == profile.overseas_parent


def test_the_printout_labels_the_reasons_as_the_parents(capsys):
    profile = CompanyProfile(query="x", identity=Identity(name="Acme UK Limited"))
    profile.overseas_parent = section()
    source.read_overseas_reasons(profile.overseas_parent, "Acme UK Limited", answers(ABOUT, [RECORD]),
                                 load=lambda _: xhtml(PAGE))
    _print_overseas_parent(profile)
    text = " ".join(capsys.readouterr().out.split())
    for wanted in ("Why the parent says its results changed", "not this company unless it says so",
                   "About the whole group", "p.1:"):
        assert wanted in text
