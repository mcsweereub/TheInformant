"""ZIP (ESEF) accounts filings, with an invented company and invented figures."""

import io
import zipfile
from datetime import date

import pytest

from informant import pipeline
from informant.schema import CompanyProfile, Financials, Identity
from informant.sources import accounts_pdf, esef
from informant.sources.accounts_pdf import get_accounts_document, narrative_document
from informant.sources.companies_house.accounts import fetch_financials, parse_number
from informant.sources.companies_house.client import CompaniesHouseError

ZIP, PDF = "application/zip", "application/pdf"


def fact(name, context, value):
    return (f'<ix:nonFraction name="ifrs-full:{name}" contextRef="{context}" unitRef="gbp" scale="6" '
            f'format="ixt:num-dot-decimal">{value}</ix:nonFraction>')


def report() -> bytes:
    """Laid out like a converted report: a div per page and per line, words split by spans."""
    contexts = "".join(
        f'<xbrli:context id="{i}"><xbrli:period>{p}</xbrli:period></xbrli:context>' for i, p in (
            ("d26", "<xbrli:startDate>2025-04-01</xbrli:startDate><xbrli:endDate>2026-03-31</xbrli:endDate>"),
            ("d25", "<xbrli:startDate>2024-04-01</xbrli:startDate><xbrli:endDate>2025-03-31</xbrli:endDate>"),
            ("i26", "<xbrli:instant>2026-03-31</xbrli:instant>"),
            ("i25", "<xbrli:instant>2025-03-31</xbrli:instant>")))
    figures = "".join(fact(n, c, v) for n, c, v in (
        ("Revenue", "d26", "1,200"), ("Revenue", "d25", "1,100"),
        ("GrossProfit", "d26", "300"), ("GrossProfit", "d25", "280"),
        ("ProfitLossFromOperatingActivities", "d26", "90"), ("ProfitLossFromOperatingActivities", "d25", "80"),
        ("NetAssetsLiabilities", "i26", "500"), ("NetAssetsLiabilities", "i25", "450")))
    pages = [
        ['Strat<span class="_ _1"></span>egic report', "Reve<span>nue rose because we opened shops."],
        ["Political donations", "The Group made no pol<span></span>itical donations in the year."],
        ["Independent auditors' report", "We have audited the financial statements."],
    ]
    body = "".join(
        '<div id="p" class="pf w0 h0">' + "".join(f'<div class="t">{line}</div>' for line in lines) + "</div>"
        for lines in pages)
    return (
        '<?xml version="1.0"?><html><head><title>hidden title</title><style>.t{}</style></head><body>'
        '<div style="display:none"><ix:header><ix:resources>' + contexts +
        '<xbrli:unit id="gbp"><xbrli:measure>iso4217:GBP</xbrli:measure></xbrli:unit>'
        "</ix:resources></ix:header></div>" + body + figures + "</body></html>").encode()


def package(files: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    return out.getvalue()


def filing(year: int) -> dict:
    return {"type": "AA", "date": f"{year}-07-01", "description": "accounts-with-accounts-type-group",
            "description_values": {"made_up_date": f"{year}-03-31"}, "transaction_id": f"t{year}",
            "links": {"document_metadata": f"doc-{year}"}}


class FakeClient:
    def __init__(self, documents: dict[str, dict[str, bytes]], years=(2026,)):
        self.documents, self.years, self.asked = documents, years, []

    def filing_history(self, number, limit=25, category=None):
        return [filing(y) for y in self.years]

    def document_formats(self, meta):
        return dict.fromkeys(self.documents[meta], {})

    def document_content(self, meta, content_type, max_bytes=0):
        self.asked.append((meta, content_type))
        if content_type not in self.documents[meta]:
            raise CompaniesHouseError("document download failed: 406")
        return self.documents[meta][content_type]


class Cache(dict):
    def put(self, key, value):
        self[key] = value


GOOD = package({"X-2026/reports/X.xhtml": report(), "X-2026/META-INF/catalog.xml": b"<catalog/>"})


# --- the ZIP -------------------------------------------------------------------------------


def test_only_the_report_is_read_and_nothing_is_written(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    data = package({"X/reports/a.xhtml": b"<html>one</html>", "X/reports/b.xhtml": b"<html>two</html>",
                    "X/notes.html": b"<html>not the report</html>", "../../escape.txt": b"no"})
    assert esef.report_xhtml(data) == b"<html>one</html>\n<html>two</html>"
    assert not list(tmp_path.iterdir())


def test_a_zip_without_the_standard_folders():
    assert esef.report_xhtml(package({"annual.html": b"<html/>"})) == b"<html/>"


@pytest.mark.parametrize("data", [b"%PDF-1.7", package({"a.xsd": b"<x/>"}), GOOD[:200]])
def test_unreadable_zips(data):
    with pytest.raises(esef.EsefError):
        esef.report_xhtml(data)


def test_size_and_file_count_caps(monkeypatch):
    big = package({"r/reports/a.xhtml": b"x" * 600, "r/reports/b.xhtml": b"x" * 600})
    monkeypatch.setattr(esef, "MAX_REPORT_BYTES", 1000)
    with pytest.raises(esef.EsefError, match="too large"):
        esef.report_xhtml(big)
    monkeypatch.setattr(esef, "MAX_MEMBERS", 1)
    with pytest.raises(esef.EsefError, match="too many"):
        esef.report_xhtml(big)


def test_page_text_keeps_split_words_whole_and_skips_hidden_parts():
    pages = esef.page_texts(report())
    assert len(pages) == 3
    assert pages[0] == "Strategic report\nRevenue rose because we opened shops."
    assert "no political donations" in pages[1]
    assert "hidden title" not in "".join(pages) and "iso4217" not in "".join(pages)


def test_a_report_without_page_marks_is_cut_into_pieces():
    html = "".join(f"<p>line {n} {'word ' * 20}</p>" for n in range(100))
    pages = esef.page_texts(f"<html><body>{html}</body></html>".encode())
    assert len(pages) > 1 and all(len(p) <= esef.CHUNK_CHARS for p in pages)
    assert sum(p.count("line ") for p in pages) == 100


def test_an_absurd_scale_is_ignored():
    assert parse_number("5", None, "999999999", None) is None


# --- the accounts lookup -------------------------------------------------------------------


def test_figures_come_from_the_zip_not_an_older_year():
    client = FakeClient({"doc-2026": {ZIP: GOOD}, "doc-2025": {PDF: b"%PDF"}}, years=(2026, 2025))
    fin = fetch_financials(client, "01234567")
    assert fin.latest_filing_format == "esef"
    latest = fin.periods[0]
    assert (latest.period_end, latest.turnover, latest.gross_profit, latest.operating_profit,
            latest.net_assets, latest.method) == (date(2026, 3, 31), 1.2e9, 3e8, 9e7, 5e8, "ixbrl")
    assert latest.source_url.endswith("/t2026/document?format=zip&download=1")
    assert [(f.meta_url, f.esef) for f in fin._scanned] == [("doc-2026", True), ("doc-2025", False)]
    assert all(f.group for f in fin._scanned)  # listed by Companies House as group accounts
    assert "no political donations" in fin._political_statement[0]
    assert [n for n in fin.notes if "PDF only" in n] == [n for n in fin.notes if "2025-03-31" in n]
    assert ("doc-2026", PDF) not in client.asked


def test_a_broken_zip_says_so():
    fin = fetch_financials(FakeClient({"doc-2026": {ZIP: b"junk"}}), "01234567")
    assert not fin.periods and not fin._scanned
    assert "2026-03-31 could not be read" in fin.notes[0]
    assert not any("PDF only" in n for n in fin.notes)


def test_a_broken_zip_falls_back_to_a_pdf_if_there_is_one():
    fin = fetch_financials(FakeClient({"doc-2026": {ZIP: b"junk", PDF: b"%PDF"}}), "01234567")
    assert fin.latest_filing_format == "pdf" and not fin._scanned[0].esef


def test_an_empty_reading_cached_by_the_old_code_is_read_again():
    cache = Cache({"doc-2026": {"periods": [], "political": None, "group_note": None}})
    client = FakeClient({"doc-2026": {ZIP: GOOD}})
    assert fetch_financials(client, "01234567", cache=cache).periods
    assert cache["doc-2026"]["format"] == "zip"
    again = fetch_financials(client, "01234567", cache=cache)
    assert again.latest_filing_format == "esef" and again._scanned[0].esef
    assert len(client.asked) == 1


# --- the text readers ----------------------------------------------------------------------


def test_the_explanation_text_is_read_without_ocr(monkeypatch):
    monkeypatch.setattr(accounts_pdf, "tesseract_path", lambda: None)
    data = esef.load_document(FakeClient({"doc-2026": {ZIP: GOOD}}), "doc-2026")
    pages, _, method = narrative_document(data)
    assert method == "text"
    assert "Revenue rose because we opened shops." in pages[0].text


def test_reasons_and_parent_loading_still_prefer_the_pdf():
    client = FakeClient({"doc-2026": {PDF: b"%PDF", ZIP: GOOD}})
    assert esef.load_document(client, "doc-2026") == b"%PDF"


def test_accounts_document_from_a_zip():
    doc = get_accounts_document(FakeClient({"doc-2026": {ZIP: GOOD}}), "01234567", "Example PLC")
    assert (doc.method, doc.total_pages) == ("annual_report", 3)
    assert doc.url.endswith("format=zip&download=1") and "no political" in doc.political_statement
    assert any("auditor" in p.topics for p in doc.pages)


def test_accounts_document_from_a_broken_zip():
    doc = get_accounts_document(FakeClient({"doc-2026": {ZIP: b"junk"}}), "01234567", "Example PLC")
    assert not doc.pages and "ZIP couldn't be read" in doc.notes[0]


def test_the_scan_reader_leaves_zip_filings_alone(monkeypatch):
    fin = fetch_financials(FakeClient({"doc-2026": {ZIP: GOOD}}), "01234567")
    profile = CompanyProfile(query="x", identity=Identity(name="Example PLC", company_number="01234567"),
                             financials=Financials())
    profile.financials = fin
    monkeypatch.setattr(pipeline, "backfill", lambda *a, **kw: pytest.fail("no scans to read"))
    assert pipeline.research_scanned_accounts(profile) is False
