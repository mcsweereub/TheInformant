"""Accounts filed as a ZIP: the ESEF report package of a listed company.

Companies House offers these only as `application/zip`. Inside is the whole annual report as
XHTML, with the consolidated statements tagged as iXBRL, plus taxonomy files that aren't
needed here. So the figures are exact (accounts.parse_ixbrl) and the text is real text, no
OCR.

The file is uploaded by the company, so it is treated as untrusted: nothing is ever written
to disk (no extraction, so member names can't point anywhere), only the report documents are
opened, and both the download and the unpacked text have size caps.
"""

from __future__ import annotations

import io
import re
import zipfile
from html.parser import HTMLParser

from .companies_house.client import MAX_SCAN_BYTES, CompaniesHouseClient, CompaniesHouseError

ZIP = "application/zip"
XHTML = "application/xhtml+xml"
PDF = "application/pdf"
MAX_ZIP_BYTES = 100_000_000  # seen: 4-5 MB (Sainsbury's, WH Smith, DFS, 2026)
MAX_REPORT_BYTES = 100_000_000  # unpacked XHTML; seen: 15-20 MB
MAX_MEMBERS = 2_000
CHUNK_CHARS = 3_000  # a "page" where the report doesn't mark its pages

# The report package standard puts the report documents in <package>/reports/.
_REPORT = re.compile(r"(^|/)reports/.*\.(xhtml|html|htm)$", re.I)
_DOCUMENT = re.compile(r"\.(xhtml|html|htm)$", re.I)


class EsefError(ValueError):
    """The ZIP couldn't be read as a report package."""


def report_xhtml(data: bytes) -> bytes:
    """The report document(s) inside a report package, joined in name order."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as package:
            members = package.infolist()
            if len(members) > MAX_MEMBERS:
                raise EsefError("the ZIP holds too many files")
            files = [m for m in members if not m.is_dir()]
            chosen = ([m for m in files if _REPORT.search(m.filename)]
                      or [m for m in files if _DOCUMENT.search(m.filename)])
            if not chosen:
                raise EsefError("the ZIP holds no XHTML report")
            parts: list[bytes] = []
            room = MAX_REPORT_BYTES
            for member in sorted(chosen, key=lambda m: m.filename):
                with package.open(member) as f:
                    part = f.read(room + 1)  # the size the ZIP declares isn't trusted
                if len(part) > room:
                    raise EsefError("the report in the ZIP is too large to process")
                room -= len(part)
                parts.append(part)
    except EsefError:
        raise
    except Exception as e:  # damaged, encrypted or an unknown compression method
        raise EsefError(f"the ZIP couldn't be opened ({type(e).__name__})") from e
    return b"\n".join(parts)


def is_xhtml(data: bytes) -> bool:
    return data.removeprefix(b"\xef\xbb\xbf").lstrip()[:5].lower() in (b"<?xml", b"<html", b"<!doc")


def load_zip(client: CompaniesHouseClient, meta_url: str) -> bytes:
    """The report XHTML of a ZIP filing."""
    return report_xhtml(client.document_content(meta_url, ZIP, max_bytes=MAX_ZIP_BYTES))


def load_document(client: CompaniesHouseClient, meta_url: str) -> bytes:
    """A filed document for the text readers: the PDF, or for a filing that has none, the
    XHTML (its own, or the one inside its ZIP)."""
    try:
        return client.document_content(meta_url, PDF, max_bytes=MAX_SCAN_BYTES)
    except CompaniesHouseError:
        formats = client.document_formats(meta_url)  # only now: most filings are PDFs
        if PDF not in formats:
            if XHTML in formats:
                return client.document_content(meta_url, XHTML, max_bytes=MAX_REPORT_BYTES)
            if ZIP in formats:
                return load_zip(client, meta_url)
        raise


# --- the report's text, page by page ------------------------------------------------------

_BLOCKS = frozenset("p div tr li br table td th h1 h2 h3 h4 h5 h6 section".split())
_UNSEEN = frozenset(("head", "script", "style", "ix:header"))


class _PageText(HTMLParser):
    """Visible text, a line per block, split where a PDF-to-HTML converter marked a page
    (pdf2htmlEX: <div class="pf ...">). Inline tags add nothing, because converted reports
    split words across spans."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.pages: list[list[str]] = [[]]
        self.marked = False
        self._unseen = 0

    def handle_starttag(self, tag, attrs):
        if tag in _UNSEEN:
            self._unseen += 1
        elif tag == "div" and "pf" in (dict(attrs).get("class") or "").split():
            if not self.marked:
                self.marked, self.pages = True, []  # what precedes page 1 isn't a page
            self.pages.append([])
        elif tag in _BLOCKS:
            self.pages[-1].append("\n")

    def handle_endtag(self, tag):
        if tag in _UNSEEN:
            self._unseen = max(0, self._unseen - 1)
        elif tag in _BLOCKS:
            self.pages[-1].append("\n")

    def handle_data(self, data):
        if not self._unseen:
            self.pages[-1].append(re.sub(r"\s+", " ", data))


def _tidy(parts: list[str]) -> str:
    text = re.sub(r"[^\S\n]+", " ", "".join(parts))
    return re.sub(r" ?\n[ \n]*", "\n", text).strip()


def _chunks(text: str) -> list[str]:
    chunks: list[str] = []
    held, size = [], 0
    for line in text.splitlines():
        if held and size + len(line) > CHUNK_CHARS:
            chunks.append("\n".join(held))
            held, size = [], 0
        held.append(line)
        size += len(line) + 1
    return chunks + (["\n".join(held)] if held else [])


_PAGE_MARK = re.compile(rb"""<div\b[^>]*\bclass=["'](?:[^"']*\s)?pf(?:\s[^"']*)?["']""")


def has_page_marks(document: bytes) -> bool:
    """Whether page_texts finds the report's own pages, rather than cutting it itself."""
    return bool(_PAGE_MARK.search(document))


def page_texts(document: bytes) -> list[str]:
    """The text of each page. A report with no page marks is cut into page-sized pieces."""
    parser = _PageText()
    parser.feed(document.decode("utf-8", errors="replace"))
    parser.close()
    pages = [_tidy(p) for p in parser.pages]
    return pages if parser.marked else _chunks(pages[0])
