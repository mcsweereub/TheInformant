"""A local index of awards published on Find a Tender (FTS), where most UK public-sector
awards made since 24 February 2025 appear.

The FTS API can't be searched by supplier, so the Open Contracting Partnership's yearly
bulk files (gzipped JSON lines, one contracting process per line, refreshed weekly, Open
Government Licence v3.0) are streamed into a local SQLite database, and rebuilt when it is
older than a week: https://data.open-contracting.org/en/publication/41

Each line is a compiled record: all of a process's notices merged, with an `id` that is
not a notice number. The notice number to link to is taken from the award's documents.
"""

from __future__ import annotations

import gzip
import json
import os
import re
import sqlite3
import tempfile
import zlib
from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx

from ..schema import utcnow
from .companies_house import normalise_company_number
from .httpsafe import safe_client
from .land_registry import Notify, data_dir
from .website.extract import legal_key

DOWNLOAD_URL = "https://data.open-contracting.org/en/publication/41/download?name={year}.jsonl.gz"
SITE_URL = "https://www.find-tender.service.gov.uk"
NOTICE_URL = SITE_URL + "/Notice/{id}"
FIRST_YEAR = 2025
REFRESH_AFTER = timedelta(days=7)
DB_NAME = "find_a_tender.sqlite"
_NOTICE_ID = re.compile(r"\d{6}-\d{4}")
_TRAILER = re.compile(r"\s*(\(.*?\)|\s-\s.*|t/a .*|trading as .*)$", re.I)
_NOT_AWARDED = {"unsuccessful", "cancelled"}

_SCHEMA = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE awards (
    ocid TEXT, award_id TEXT, released TEXT, buyer TEXT, title TEXT, value REAL, vat INTEGER,
    awarded TEXT, start TEXT, end TEXT, category TEXT, suppliers INTEGER, notice TEXT,
    PRIMARY KEY (ocid, award_id));
CREATE TABLE suppliers (ocid TEXT, award_id TEXT, number TEXT, name_key TEXT);
CREATE INDEX suppliers_award ON suppliers (ocid, award_id);
"""
# built after loading: much faster than keeping them up to date row by row
_INDEXES = """
CREATE INDEX suppliers_number ON suppliers (number);
CREATE INDEX suppliers_name ON suppliers (name_key);
"""


def name_key(name: str) -> str:
    """A supplier name as written on a notice, ready to compare: 'SOFTCAT LTD - FCA' -> 'softcat'."""
    return legal_key(_TRAILER.sub("", name))


# --- reading one record ----------------------------------------------------------------------


def _day(value) -> str | None:
    try:
        return date.fromisoformat(str(value)[:10]).isoformat()
    except ValueError:
        return None


def _instant(value) -> str:
    """A timestamp as UTC text, so that two can be compared whatever their offsets."""
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return ""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC).isoformat()


def company_number_of(party: dict) -> str | None:
    """The party's Companies House number, if it gives a believable one. Some GB-COH ids
    are names, VAT numbers or other registers' numbers."""
    for ident in [party.get("identifier"), *(party.get("additionalIdentifiers") or [])]:
        if ident and ident.get("scheme") == "GB-COH":
            number = normalise_company_number(str(ident.get("id") or ""))
            if number and number.strip("0"):
                return number
    return None


def _value(records: list[dict]) -> tuple[float | None, bool]:
    """(amount, includes VAT) from the first record that states one in pounds."""
    for record in records:
        value = record.get("value") or {}
        if value.get("currency") not in (None, "GBP"):
            continue
        for key, vat in (("amount", False), ("amountGross", True)):
            amount = value.get(key)
            if isinstance(amount, int | float) and amount > 0:
                return float(amount), vat
    return None, False


def _notice(records: list[dict], award_id: str) -> tuple[str | None, str | None]:
    """(latest notice number, date of the first notice) for an award."""
    docs = [d for r in records for d in r.get("documents") or []
            if _NOTICE_ID.fullmatch(str(d.get("id") or ""))]
    docs.sort(key=lambda d: _instant(d.get("datePublished")))
    if docs:
        return docs[-1]["id"], _day(docs[0].get("datePublished"))
    # older notices attach no document, but number their awards after the notice
    m = _NOTICE_ID.match(award_id)
    return (m.group(0) if m else None), None


def _category(award: dict, tender: dict) -> str | None:
    for item in award.get("items") or []:
        for c in item.get("additionalClassifications") or []:
            if c.get("description"):
                return c["description"]
    return (tender.get("classification") or {}).get("description")


def read_record(record: dict) -> Iterable[tuple[tuple, set[tuple[str | None, str]]]]:
    """(award row, {(company number, name key) of each supplier}) for each award made."""
    ocid = record.get("ocid")
    if not ocid:
        return
    tender = record.get("tender") or {}
    parties = {p.get("id"): p for p in record.get("parties") or []}
    buyer = (record.get("buyer") or {}).get("name") or next(
        (p.get("name") for p in parties.values() if "buyer" in (p.get("roles") or [])), None)
    contracts: dict = {}
    for c in record.get("contracts") or []:
        contracts.setdefault(c.get("awardID"), []).append(c)
    awards = [a for a in record.get("awards") or []
              if a.get("suppliers") and a.get("status") not in _NOT_AWARDED]
    # A framework can list each of its suppliers under a separate award: none of them
    # was won alone.
    framework = (tender.get("techniques") or {}).get("hasFrameworkAgreement")
    everyone = {s.get("id") or s.get("name") for a in awards for s in a["suppliers"]}
    released = _instant(record.get("date"))

    for award in awards:
        award_id = str(award.get("id") or "")
        signed = contracts.get(award.get("id"), [])
        records = [*signed, award]  # a signed contract is better evidence than its award
        value, vat = _value(records)
        notice, published = _notice(records, award_id)
        period = next((p for p in [c.get("period") for c in signed] + [award.get("contractPeriod")]
                       if p), {})
        title = next((t for t in [r.get("title") for r in records] + [tender.get("title")] if t), "")
        awarded = next((d for d in [_day(c.get("dateSigned")) for c in signed]
                        + [_day(award.get("date"))] if d), published)
        keys: set[tuple[str | None, str]] = set()
        ids = set()
        for ref in award["suppliers"]:
            party = parties.get(ref.get("id")) or {}
            ids.add(ref.get("id") or ref.get("name"))
            number = company_number_of(party)
            names = [ref.get("name"), party.get("name"),
                     (party.get("identifier") or {}).get("legalName")]
            keys |= {(number, name_key(n)) for n in names if n}
        suppliers = len(everyone) if framework else len(ids)
        row = (ocid, award_id, released, buyer, title.strip(), value, vat, awarded,
               _day(period.get("startDate")), _day(period.get("endDate")),
               _category(award, tender), suppliers, notice)
        yield row, keys


def _load(conn: sqlite3.Connection, record: dict) -> None:
    """Add one record's awards, keeping the latest release of each ocid + award id."""
    for row, keys in read_record(record):
        ocid, award_id, released = row[:3]
        old = conn.execute("SELECT released FROM awards WHERE ocid = ? AND award_id = ?",
                           (ocid, award_id)).fetchone()
        if old:
            if old[0] > released:
                continue
            conn.execute("DELETE FROM suppliers WHERE ocid = ? AND award_id = ?", (ocid, award_id))
        conn.execute(f"INSERT OR REPLACE INTO awards VALUES ({','.join('?' * len(row))})", row)
        conn.executemany("INSERT INTO suppliers VALUES (?, ?, ?, ?)",
                         [(ocid, award_id, number, key) for number, key in keys])


# --- the local database ----------------------------------------------------------------------


class AwardStore:
    """The local index of Find a Tender awards."""

    def __init__(self, path: Path | None = None):
        self.path = path or data_dir() / DB_NAME

    def exists(self) -> bool:
        return self.path.is_file()

    def _read(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        conn = sqlite3.connect(f"file:{self.path.resolve().as_posix()}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        try:
            return conn.execute(sql, params).fetchall()
        finally:
            conn.close()

    def built_at(self) -> datetime | None:
        if not self.exists():
            return None
        try:
            rows = self._read("SELECT value FROM meta WHERE key = 'built_at'")
            return datetime.fromisoformat(rows[0]["value"])
        except (sqlite3.Error, IndexError, ValueError):
            return None

    def build(self, files: Iterable[Path], notify: Notify | None = None) -> int:
        """A fresh database from the bulk files, swapped in only when complete."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=".fts.", suffix=".sqlite", dir=self.path.parent)
        os.close(fd)
        tmp = Path(tmp_name)
        try:
            conn = sqlite3.connect(tmp)
            try:
                conn.execute("PRAGMA journal_mode=OFF")
                conn.execute("PRAGMA synchronous=OFF")
                conn.executescript(_SCHEMA)
                for file in files:
                    if notify:
                        notify(f"indexing {file.name}")
                    with gzip.open(file, "rt", encoding="utf-8") as lines:
                        for line in lines:
                            try:
                                _load(conn, json.loads(line))
                            except (ValueError, TypeError, AttributeError):
                                continue  # one malformed record must not lose the rest
                count = conn.execute("SELECT COUNT(*) FROM awards").fetchone()[0]
                if not count:
                    raise ValueError("no awards in the downloaded files (has their format changed?)")
                conn.executescript(_INDEXES)
                conn.execute("INSERT INTO meta VALUES ('built_at', ?)", (utcnow().isoformat(),))
                conn.commit()
            finally:
                conn.close()
            os.replace(tmp, self.path)
        finally:
            tmp.unlink(missing_ok=True)
        return count

    def awards_to(self, company_number: str | None, company_name: str) -> list[sqlite3.Row]:
        """Awards naming the company: by its number, else by its name where the notice
        gives no number. A notice with a different number is a different company."""
        number = normalise_company_number(company_number or "")
        key = legal_key(company_name)
        if len(key) < 3:
            key = None  # too short to match by name alone
        return self._read(
            "SELECT a.* FROM awards a JOIN ("
            "  SELECT ocid, award_id FROM suppliers WHERE number = ?"
            "  UNION SELECT ocid, award_id FROM suppliers WHERE name_key = ? AND number IS NULL"
            ") s ON a.ocid = s.ocid AND a.award_id = s.award_id "
            "ORDER BY a.awarded DESC, a.ocid, a.award_id", (number, key))


# --- keeping it current ----------------------------------------------------------------------


def _download(http: httpx.Client, url: str, dest: Path) -> None:
    with http.stream("GET", url) as resp:
        resp.raise_for_status()
        with dest.open("wb") as f:
            for chunk in resp.iter_bytes(1 << 20):
                f.write(chunk)


def update(store: AwardStore, *, http: httpx.Client | None = None,
           notify: Notify | None = None) -> int:
    """Download every year's file from 2025 and rebuild the index. Returns the award count."""
    own = http is None
    http = http or safe_client(timeout=120)
    this_year = utcnow().year
    try:
        store.path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".fts-download.", dir=store.path.parent) as work:
            files = []
            for year in range(FIRST_YEAR, this_year + 1):
                dest = Path(work) / f"{year}.jsonl.gz"
                if notify:
                    notify(f"downloading Find a Tender awards for {year}")
                try:
                    _download(http, DOWNLOAD_URL.format(year=year), dest)
                except httpx.HTTPStatusError as e:
                    # early in January the new year's file may not exist yet
                    if e.response.status_code == 404 and year == this_year and files:
                        continue
                    raise
                files.append(dest)
            return store.build(files, notify)
    finally:
        if own:
            http.close()


def keep_current(store: AwardStore, notify: Notify | None = None) -> str | None:
    """For lookups: (re)build the index when it is missing or over a week old. Returns a
    note when that fails; an older copy stays in use."""
    built = store.built_at()
    if built is not None and utcnow() - built < REFRESH_AFTER:
        return None
    try:
        update(store, notify=notify)
    except (httpx.HTTPError, OSError, EOFError, zlib.error, ValueError, sqlite3.Error) as e:
        had = (f"using the copy from {built.date().isoformat()}" if built
               else "so its awards are missing")
        return f"Find a Tender data could not be downloaded ({type(e).__name__}); {had}"
    return None
