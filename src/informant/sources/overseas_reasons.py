"""Why the overseas parent's results changed, from its newest annual report.

The report is one of the documents the `overseas` step links: ESEF XHTML (filings.xbrl.org),
a 10-K or 20-F (SEC) or the accounts PDF from Norway's register. These run to hundreds of
pages in several languages, so the UK rule (every page before the auditor's report) doesn't
work. Instead: a US filing is cut to its management discussion, and pages are then taken by
how many sentences tie a result to a change and a cause.

The model call, the quote checks and who each reason is about are the PARENT_ACC ones
(llm/parent_reasons.py). Nothing here is ever the company's own.
"""

from __future__ import annotations

import io
import logging
import os
import re
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

import httpx

from ..llm.backends.base import CompleteFn
from ..llm.parent_reasons import PARENT_PROMPT, ParentExtraction, check_parent_reasons, names_company
from ..schema import AccountsRead, FinancialPeriod, GroupDocument, OverseasParentAccounts
from . import sec_edgar
from .accounts_pdf import (
    NATIVE_OCR_WIDTH,
    QUICK_OCR_WIDTH,
    PdfPage,
    _ocr,
    has_text_layer,
    pdf_page_texts,
    tesseract_path,
)
from .columns import read_in_columns
from .esef import _chunks, has_page_marks, is_xhtml, page_texts, report_xhtml
from .fetchutil import api_client
from .httpsafe import get_capped
from .reasons import _dropped_note, _leave_out_people, _read, _without_repeats
from .scan_backfill import Filing

VERSION = 1  # bump when the pages taken or the prompt change, so reports are read again
MAX_REPORT_BYTES = 150_000_000  # seen: 94 MB (Sodexo's XHTML, 2026)
DOWNLOAD_ATTEMPTS = 3  # filings.xbrl.org drops connections
RETRY_WAIT = 5.0
MAX_CHARS = 200_000  # what one model call is given; under llm.reasons.MAX_PAGE_CHARS
MAX_PAGES = 70
MAX_NAMED_PAGES = 3  # pages naming the subsidiary, which can place it in a division
MAX_SCAN_PAGES = 600
MIN_TURN_CONFIDENCE = 2.0  # Tesseract's own measure; true sideways pages scored 10 to 15
MIN_SECTION_CHARS = 5_000  # shorter is a cross-reference or a contents entry

OVERSEAS_PROMPT = PARENT_PROMPT + """

These pages are from the parent's own annual report and may not be in English. Write measure and reason in English (translate the parent's name for the figure literally, without renaming it). Copy quote and membership_quote in the language of the pages, never translated. Write any number in reason exactly as the quote prints it, keeping its decimal commas and spaces, or leave it out. accounts_year_end is the year-end of the report's group accounts."""


class ReportError(ValueError):
    """The report couldn't be fetched or read; the message says why."""


# --- getting the report ------------------------------------------------------------------


def download(url: str) -> bytes:
    if (urlparse(url).hostname or "").endswith("sec.gov"):
        contact = (os.environ.get(sec_edgar.CONTACT_SETTING) or "").strip()
        if not contact:
            raise ReportError(sec_edgar.OFF_NOTE)
        client = sec_edgar.sec_client(contact)
    else:
        client = api_client(timeout=180)
    with client as http:
        for attempt in range(DOWNLOAD_ATTEMPTS):
            try:
                resp, body = get_capped(http, url, MAX_REPORT_BYTES)
                resp.raise_for_status()
                return body
            except httpx.TransportError as e:
                if attempt == DOWNLOAD_ATTEMPTS - 1:
                    raise ReportError(f"the download failed ({type(e).__name__})") from e
                time.sleep(RETRY_WAIT * 2 ** attempt)
            except httpx.HTTPError as e:
                raise ReportError(f"the download failed ({type(e).__name__})") from e
    raise ReportError("the download failed")


# --- the US management discussion ----------------------------------------------------------

# form -> (heading that starts the discussion, heading that ends it)
_SECTIONS = {
    "10-K": (r"item\s*7\s*[.:|—–-]*\s*management\W{0,3}s?\s+discussion", r"item\s*(7\s*a|8)\b"),
    "20-F": (r"item\s*5\s*[.:|—–-]*\s*operating\s+and\s+financial\s+review", r"item\s*6\b"),
}


def discussion(text: str, form: str) -> str | None:
    """The 10-K's Item 7 or the 20-F's Item 5: the longest stretch from such a heading to
    the next item, which passes over the contents list. None if the form has none."""
    if form not in _SECTIONS:
        return None
    start, end = (re.compile(rf"^[ \t|]*{p}", re.I | re.M) for p in _SECTIONS[form])
    best = ""
    for m in start.finditer(text):
        stop = end.search(text, m.end())
        if stop and stop.start() - m.start() > len(best):
            best = text[m.start():stop.start()]
    return best if len(best) >= MIN_SECTION_CHARS else None


# --- which pages -----------------------------------------------------------------------------

# A sentence counts when it has all three: a result, a change in it and a cause. English,
# French, Spanish, Italian, German, Dutch, Norwegian, Danish and Swedish, as stems. A "." in
# the Scandinavian ones stands for a letter that OCR without that language's data gets wrong
# (seen: "pd grunn av", "a@kning", "hayere").
_RESULT = re.compile(
    r"\b(revenue|turnover|sales|profit|margin|earnings|income|costs?|expenses?|cash|ebit\w*|"
    r"chiffre d.affaires|r[ée]sultat|marge|b[ée]n[ée]fice|charges|tr[ée]sorerie|"
    r"ingresos|resultado|margen|beneficio|cifra de negocios|gastos|ventas|"
    r"ricavi|risultato|margine|utile|costi|"
    r"umsatz\w*|ergebnis\w*|gewinn\w*|erl[öo]s\w*|aufwand\w*|"
    r"omzet|resultaat|winst|kosten|"
    r"\w*inntekt\w*|omsetning\w*|\w*resultat\w*|marginen?|kostnad\w*|oms[æa]tning\w*|int[äa]kt\w*)", re.I)
_CHANGE = re.compile(
    r"\b(increas\w*|decreas\w*|rose|risen|fell|fallen|grew|grown|growth|improv\w*|declin\w*|"
    r"reduc\w*|higher|lower|"
    r"hausse|baisse|croissance|augment\w*|diminu\w*|progress\w*|recul\w*|am[ée]lior\w*|"
    r"increment\w*|aument\w*|disminu\w*|reducci[óo]n|descens\w*|crecimiento|mejora\w*|ca[íi]da|subida|"
    r"crescita|calo|riduzione|miglior\w*|"
    r"anstieg|r[üu]ckgang|gestiegen|gesunken|erh[öo]h\w*|verringer\w*|h[öo]her\w*|niedriger\w*|wachstum|"
    r"toename|afname|gestegen|gedaald|hoger\w*|lager\w*|groei|daling|stijging|"
    r"\w*kning\w*|.kte|redusert\w*|reduserte|reduksjon|nedgang|vekst|h.yere|lavere|steg|falt|"
    r"stigning|fald|h[øo]jere|[öo]kning|[öo]kade|minsk\w*|h[öo]gre|l[äa]gre|tillv[äa]xt)\b", re.I)
_CAUSE = re.compile(
    r"\b(due to|because|driven|as a result|result\w* (of|from)|reflect\w*|following|owing to|led by|"
    r"led to|attribut\w*|impact\w*|contribut\w*|thanks to|offset\w*|primarily|mainly|"
    r"en raison|gr[âa]ce [àa]|du fait|li[ée]e?s? [àa]|port[ée]e? par|r[ée]sult\w+ de|sous l.effet|"
    r"principalement|compte tenu|suite [àa]|refl[èe]t\w*|"
    r"debido|gracias|como consecuencia|impulsad\w*|derivad\w*|principalmente|explicad\w*|motivad\w*|"
    r"grazie|a causa|per effetto|dovut\w*|trainat\w*|"
    r"aufgrund|infolge|wegen|bedingt|zur[üu]ckzuf[üu]hren|haupts[äa]chlich|"
    r"als gevolg|vanwege|dankzij|voornamelijk|"
    r"skyldes|skyldtes|p. grunn av|grunnet|som f.lge|hovedsakelig|drevet|bidro|reflekterer|"
    r"p.virket|f.rte til|p. grund af|p. grund av|till f.ljd|fr.mst|drivet)\b", re.I)


def explains(text: str) -> int:
    """How many sentences on the page say why a result changed."""
    flat = " ".join(text.split())
    return sum(1 for s in re.split(r"(?<=[.!?])\s+", flat)
               if len(s) < 600 and _CAUSE.search(s) and _CHANGE.search(s) and _RESULT.search(s))


def choose(texts: list[str], names: list[str], parent_name: str | None) -> tuple[list[int], bool]:
    """(page indexes to send, in order; whether any page looked like an explanation). All of
    a short document; otherwise the pages naming the subsidiary, then those that explain most."""
    if sum(map(len, texts)) <= MAX_CHARS:
        return [i for i, t in enumerate(texts) if t.strip()], True
    scores = [explains(t) for t in texts]
    named = [i for i, t in enumerate(texts) if names_company(t, names, parent_name)][:MAX_NAMED_PAGES]
    best = sorted((i for i, s in enumerate(scores) if s), key=lambda i: (-scores[i], i))
    order = list(dict.fromkeys(named + (best or list(range(len(texts))))))
    kept, room = [], MAX_CHARS
    for i in order:
        if len(kept) < MAX_PAGES and len(texts[i]) <= room and texts[i].strip():
            kept.append(i)
            room -= len(texts[i])
    return sorted(kept), bool(best)


def upright(image):
    """The scan the right way up. Norway's filings hold landscape pages stored sideways, which
    OCR reads as nonsense."""
    import pytesseract

    if image is None:
        return None
    try:
        found = pytesseract.image_to_osd(image.convert("L"), output_type=pytesseract.Output.DICT)
    except Exception:  # too little text to tell, or no orientation data installed
        return image
    if found.get("rotate") and found.get("orientation_conf", 0) >= MIN_TURN_CONFIDENCE:
        return image.convert("L").rotate(-found["rotate"], expand=True)  # it counts clockwise
    return image


def _read_note(chosen: list[int], total: int, matched: bool) -> str:
    if not matched:
        return "no page was recognised as explaining results; the first pages were read"
    return f"{len(chosen)} of {total} pages were read: those that explain most"


def _scan_pages(data: bytes, names: list[str], parent_name: str | None, say: Callable[[str], None],
                ) -> tuple[list[PdfPage], list[str]]:
    """OCR a scanned PDF: every page quickly, then the chosen ones at full detail. Page
    images are decoded a few at a time; hundreds at once take gigabytes."""
    import pytesseract
    from pypdf import PdfReader

    logging.getLogger("pypdf").setLevel(logging.ERROR)
    pytesseract.pytesseract.tesseract_cmd = tesseract_path()
    reader = PdfReader(io.BytesIO(data))
    total = min(len(reader.pages), MAX_SCAN_PAGES)
    workers = max(2, min(12, (os.cpu_count() or 4) - 1))

    def image(i: int):
        try:
            found = reader.pages[i].images
            return found[0].image if found else None
        except Exception:
            return None

    turned: dict[int, object] = {}  # page index -> whether it needed turning

    def read_quickly(i_image):
        i, im = i_image
        fixed = upright(im)
        turned[i] = fixed is not im
        # A landscape page shrunk to a portrait page's width is too small to read.
        wide = fixed is not None and fixed.width > fixed.height
        return _ocr(fixed, QUICK_OCR_WIDTH * 2 if wide else QUICK_OCR_WIDTH)

    say(f"Reading {total} scanned pages (quick pass)")
    quick: list[str] = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for at in range(0, total, workers * 2):
            batch = [(i, image(i)) for i in range(at, min(at + workers * 2, total))]
            quick += pool.map(read_quickly, batch)
        chosen, matched = choose(quick, names, parent_name)
        say(f"Reading {len(chosen)} chosen pages at full detail")
        pages: list[PdfPage] = []
        for at in range(0, len(chosen), workers):
            part = chosen[at:at + workers]
            sharp = pool.map(lambda im: read_in_columns(im, lambda c: _ocr(c, NATIVE_OCR_WIDTH))
                             if im is not None else "",
                             [upright(image(i)) if turned.get(i) else image(i) for i in part])
            pages += [PdfPage(i + 1, text or quick[i]) for i, text in zip(part, sharp, strict=True)]
    notes = [_read_note(chosen, total, matched)]
    if len(reader.pages) > total:
        notes.append(f"only the first {total} of {len(reader.pages)} scanned pages were looked at")
    return pages, notes


def report_pages(data: bytes, form: str | None, names: list[str], parent_name: str | None,
                 say: Callable[[str], None]) -> tuple[list[PdfPage], list[str], str, bool]:
    """(pages to send, notes, "text" or "ocr", whether the page numbers are only the
    program's own sections)."""
    if data[:2] == b"PK":  # a report package rather than the report itself
        data = report_xhtml(data)
    notes: list[str] = []
    sections = False
    if is_xhtml(data):
        sections = not has_page_marks(data)
        texts = page_texts(data)
        if form in _SECTIONS:
            part = discussion("\n".join(texts), form)
            if part:
                texts, sections = _chunks(part), True
            else:
                notes.append(f"the {form}'s management discussion wasn't found under its heading "
                             "(it may be in an exhibit); the whole document was searched")
    elif data.startswith(b"%PDF"):
        texts = pdf_page_texts(data)
        if not has_text_layer(texts):
            if tesseract_path() is None:
                raise ReportError("it is a scanned image and Tesseract (OCR) isn't installed")
            pages, ocr_notes = _scan_pages(data, names, parent_name, say)
            return pages, ocr_notes, "ocr", False
    else:
        raise ReportError("it is neither a web page nor a PDF")
    chosen, matched = choose(texts, names, parent_name)
    if not matched or len(chosen) < sum(1 for t in texts if t.strip()):
        notes.append(_read_note(chosen, len(texts), matched))
    return [PdfPage(i + 1, texts[i]) for i in chosen], notes, "text", sections


# --- the reasons -------------------------------------------------------------------------------


def _form(document: GroupDocument) -> str | None:
    m = re.search(r"\bForm (10-K|20-F|40-F)$", document.title)
    return m.group(1) if m else None


def newest_report(section: OverseasParentAccounts) -> GroupDocument | None:
    """The newest linked document that is an annual report with a year end."""
    dated = [d for d in section.documents if d.annual and d.period_end]
    return max(dated, key=lambda d: d.period_end, default=None)


def read_overseas_reasons(section: OverseasParentAccounts, company_name: str, complete: CompleteFn, *,
                          cache=None, periods: list[FinancialPeriod] = (), previous_names: list[str] = (),
                          progress: Callable[[str], None] | None = None,
                          names_person: Callable[[str], bool] | None = None,
                          load: Callable[[str], bytes] = download) -> None:
    """Fill `section.reasons` from the newest annual report. Failures become notes."""
    say = progress or (lambda _: None)
    document = newest_report(section)
    if document is None:
        section.notes.append("parent's reasons: no annual report to read")
        return
    label = f"parent's annual report to {document.period_end}"
    form = _form(document)
    if form == "40-F":
        section.notes.append(f"{label}: a 40-F keeps the discussion in exhibits, which aren't read")
        return
    names = [company_name, *previous_names]
    parent_name = section.matched_name or (section.parent.name if section.parent else None)
    url = document.url
    key = f"{url}#overseasreasons{VERSION}:{company_name}"
    sections = [False]

    def pages_of():
        say(f"Downloading the {label}")
        pages, notes, method, sections[0] = report_pages(load(url), form, names, parent_name, say)
        if sections[0]:
            notes.append("this report marks no page numbers: each \"part\" is a section cut by "
                         "this program")
            if cache is not None:
                cache.put(key + "#sections", {"sections": True})
        return pages, notes, method

    header = (f"Subsidiary: {company_name}\nParent: {parent_name}\n"
              f"Annual report for the year to: {document.period_end.isoformat()}")
    try:
        filing = Filing(document.period_end, "", url, url, lambda: load(url))
        held, problems = _read(filing, key, label, company_name, OVERSEAS_PROMPT, ParentExtraction,
                               complete, cache, say, header, pages_of=pages_of)
        section.notes += problems
        if held is None:
            return
        found = ParentExtraction.model_validate({**held["about"], "reasons": held["records"]})
    except Exception as e:  # the figures and links must survive a report that can't be read
        section.notes.append(f"{label}: reasons not read: {e}")
        return
    # The source that matched the parent knows its name; a UK company number isn't a
    # foreign parent's.
    found.parent_name, found.parent_number = parent_name or "", ""
    checked = check_parent_reasons(found, [(n, t) for n, t in held["pages"]], document.period_end,
                                   url, names, periods, known_parent=parent_name)
    _leave_out_people(checked, names_person)
    for d in checked.drivers:
        d.filing_period_end = None  # not filed on this company's record
        if held["method"] == "ocr":  # seen: "71,5 %" read as "715 %"; the quote still shows it
            d.from_value = d.to_value = None
        if d.currency is None and section.years:
            d.currency = section.years[0].currency  # tagged figures: DKK, NOK and the like
    read = AccountsRead(period_end=checked.year_end, url=url, method=held["method"],
                        pages=len(held["pages"]), dropped=len(checked.dropped))
    section.reasons = _without_repeats(checked.drivers, [read])
    section.reasons_read = [read]
    section.pages_are_sections = sections[0] or bool(cache is not None and cache.get(key + "#sections"))
    section.notes += [f"{label}: {note}" for note in held.get("notes", [])]
    if held["method"] == "ocr":
        section.notes.append(f"{label}: read from a scan, so letters and figures in the quotes "
                             "may be misread; check them in the report")
    section.notes += _dropped_note(checked.dropped, "group reason(s)")
