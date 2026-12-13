"""Kentucky: the Kentucky Career Center's WARN notices.

The Kentucky Career Center (Education and Labor Cabinet) lists its WARN
notices in two files linked from its news page on kcc.ky.gov, under "WARN
Notices by Year": "WARN Notice Report", a CSV of this year's notices whose
name carries the day it was exported (WARN Report 12092026.csv when this was
written, about 10 kB), and "Prior Years WARN Notices", a workbook with a
sheet per year from 2017 to last year (about 120 kB). The page also links
older files (1998-2016, a 2023 report), which are not read. The names
change, so a run reads the page first, takes both links from it, and then
reads the CSV and the workbook, a second apart: three requests. The host's
robots.txt allowed the page to a GitHub runner. The site did not answer
requests from outside the United States, so this module was written from
copies a runner fetched.

The CSV is served as application/octet-stream; it is read as UTF-8 (with
or without a byte-order mark) and, failing that, as Windows-1252. Its
columns: Date Received, Workforce Board, County, Company: Company Name,
NAICS, Number of Employees Affected, Closure or Layoff?, Projected Date,
Trade, Type of Employees Affected, Notice Type, Notice URL and Notice:
Notice Number ("Notice 2880"). The workbook's sheets have the same notices
in fewer columns: Date Received, Region (the workforce board), an unnamed
column (in older sheets "County") with the county, Company Name, NAICS
Code, Employees, Closure or Layoff?, Projected Date, Trade, Notice URL and
Notice Link (a formula). Neither has a notice date of its own, so the date
received is stored as the notice date. The workforce board is stored as
the region, the NAICS code as the industry ("NAICS 541715"), and "Closure"
or "Layoff" as the type. Trade, the union status, the notice type and the
notice itself (a file on the cabinet's Salesforce system, with contact
details) are not read.

A run reads the CSV and the year sheets from last year on, and keeps the
rows received on or after 1 January of last year.

A row is one notice. The CSV numbers them, but the workbook does not, and a
notice moves from the CSV to the workbook when the year turns; the CSV also
repeats some notices of last December that the workbook has (with an
amended projected date in one case). So that one notice is one notice in
either file, the filing is taken to be the company and the date received,
as for New York and Washington, rather than the number; a notice the CSV
has is not read again from the workbook. Two notices of one company on one
day ("RNDC of Kentucky, LLC", Notice 2844 and 2845) are thus one notice
with two rows. The county and the rest are read the same way from both
files, so that a row keeps its key when it moves.

The files are typed by hand:

- The county is a Kentucky county, typed "Jefferson", "Jefferson  " or
  "Jefferson County - Louisville", and stored as "Jefferson County"
  (California's form); "Out of the State County", "Out of the State " and
  "Out of State" are left empty, and anything else ("Statewide") is kept as
  typed.
- Dates are text ("12/3/2026") or date cells, and in the 2019 sheet one row
  has spreadsheet serial numbers; all are read. A row whose date received
  cannot be read is skipped.
- The number affected is sometimes empty; it is then None.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import logging
import re
import time
import warnings
from collections.abc import Iterable
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx
from openpyxl import load_workbook
from openpyxl.utils.datetime import from_excel

from warnbot import fetch

log = logging.getLogger(__name__)

STATE = "KY"
PAGE = "https://kcc.ky.gov/Pages/News.aspx"
HISTORY_YEARS = 1  # whole years kept before the current one
DELAY = 1  # seconds between requests
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_COLUMNS = 30  # the 2023 sheet claims 26 columns, eleven of them used
HEADER_WITHIN = 10  # rows in which a sheet's header is looked for

# Column (lower case) in the CSV or the workbook -> what it holds; None for columns read past.
COLUMNS: dict[str, str | None] = {
    "date received": "notice_date",
    "workforce board": "region",
    "region": "region",
    "county": "county",
    "company: company name": "company",
    "company name": "company",
    "naics": "naics",
    "naics code": "naics",
    "number of employees affected": "employees",
    "employees": "employees",
    "closure or layoff?": "type",
    "projected date": "effective_date",
    "trade": None,
    "type of employees affected": None,
    "notice type": None,
    "notice url": None,
    "notice link": None,
    "notice: notice number": None,
}
REQUIRED = ("date received",)  # and one of the company columns

# fmt: off
COUNTIES = frozenset((
    "adair", "allen", "anderson", "ballard", "barren", "bath", "bell", "boone", "bourbon",
    "boyd", "boyle", "bracken", "breathitt", "breckinridge", "bullitt", "butler", "caldwell",
    "calloway", "campbell", "carlisle", "carroll", "carter", "casey", "christian", "clark",
    "clay", "clinton", "crittenden", "cumberland", "daviess", "edmonson", "elliott", "estill",
    "fayette", "fleming", "floyd", "franklin", "fulton", "gallatin", "garrard", "grant",
    "graves", "grayson", "green", "greenup", "hancock", "hardin", "harlan", "harrison", "hart",
    "henderson", "henry", "hickman", "hopkins", "jackson", "jefferson", "jessamine", "johnson",
    "kenton", "knott", "knox", "larue", "laurel", "lawrence", "lee", "leslie", "letcher",
    "lewis", "lincoln", "livingston", "logan", "lyon", "mccracken", "mccreary", "mclean",
    "madison", "magoffin", "marion", "marshall", "martin", "mason", "meade", "menifee",
    "mercer", "metcalfe", "monroe", "montgomery", "morgan", "muhlenberg", "nelson", "nicholas",
    "ohio", "oldham", "owen", "owsley", "pendleton", "perry", "pike", "powell", "pulaski",
    "robertson", "rockcastle", "rowan", "russell", "scott", "shelby", "simpson", "spencer",
    "taylor", "todd", "trigg", "trimble", "union", "warren", "washington", "wayne", "webster",
    "whitley", "wolfe", "woodford",
))
# fmt: on

_SHEET_YEAR = re.compile(r"\s*(20\d{2})\s*")
_DATE = re.compile(r"(?<![\d/])(\d{1,2})/(\d{1,2})/(\d{4}|\d{2})(?![\d/])")
_SERIAL = range(20000, 80000)  # spreadsheet day numbers from 1954 to 2119


def _text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value)).strip() if value is not None else ""


def _date(value: Any) -> str | None:
    """A date cell, a day number, or the first 'M/D/YYYY' in the text, as an ISO date."""
    if isinstance(value, int) and not isinstance(value, bool) and value in _SERIAL:
        value = from_excel(value)
    if isinstance(value, dt.datetime):
        value = value.date()
    if isinstance(value, dt.date):
        return value.isoformat()
    for match in _DATE.finditer(_text(value)):
        month, day, year = (int(part) for part in match.groups())
        try:
            return dt.date(year + 2000 if year < 100 else year, month, day).isoformat()
        except ValueError:
            continue
    return None


def _int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value.is_integer() else None
    text = _text(value).replace(",", "")
    return int(text) if text.isdigit() else None


def _naics(value: Any) -> str | None:
    """'541715' or 541715 -> 'NAICS 541715'; anything else (a stray date) -> None."""
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        return None
    code = _text(value)
    return f"NAICS {code}" if code.isdigit() else None


def _county(value: Any) -> str:
    """'Jefferson  ' and 'Jefferson County - Louisville' -> 'Jefferson County'.

    Out of state -> ''; anything that is not a Kentucky county, as typed.
    """
    typed = _text(value)
    name = re.sub(r"\s+county$", "", re.sub(r"\s+-\s+.*$", "", typed), flags=re.IGNORECASE)
    if name.lower() in COUNTIES:
        return f"{name} County"
    if typed.lower().startswith("out of"):
        return ""
    return typed


def _row(record: dict[str, Any]) -> dict[str, Any] | None:
    """One row from a record of raw cells; None if it has no company or no readable date."""
    company = _text(record.get("company"))
    if not company:
        return None
    notice_date = _date(record.get("notice_date"))
    if not notice_date:
        log.warning(
            "Kentucky row with date received %r skipped: %s", record.get("notice_date"), company
        )
        return None
    return {
        "state": STATE,
        "county": _county(record.get("county")),
        "notice_date": notice_date,
        "processed_date": None,
        "effective_date": _date(record.get("effective_date")),
        "company": company,
        "layoff_closure": _text(record.get("type")),
        "employees": _int(record.get("employees")),
        "address": "",
        "industry": _naics(record.get("naics")),
        "city": None,
        "region": _text(record.get("region")) or None,
        # The CSV's notice number is not in the workbook: the filing is the
        # company and the date received, in either file.
        "notice_ref": f"{company} | {notice_date}",
    }


def _names(cells: Iterable[Any]) -> list[str] | None:
    """A header row's column names, or None if the row is not the header."""
    names = [_text(cell).lower() for cell in cells]
    if not all(name in names for name in REQUIRED):
        return None
    if not any(COLUMNS.get(name) == "company" for name in names):
        return None
    # The workbook's newer sheets leave the county's heading empty.
    if "county" not in names and "region" in names:
        after = names.index("region") + 1
        if after < len(names) and not names[after]:
            names[after] = "county"
    unknown = sorted({name for name in names if name} - set(COLUMNS))
    if unknown:
        log.warning("Unrecognised Kentucky column(s), ignored: %s", ", ".join(unknown))
    return names


def _records(lines: Iterable[Iterable[Any]]) -> list[dict[str, Any]] | None:
    """Rows of cells as dicts of raw cells, after the header; None if there is no header."""
    names: list[str] | None = None
    records: list[dict[str, Any]] = []
    for count, cells in enumerate(lines):
        if names is None:
            if count >= HEADER_WITHIN:
                return None
            names = _names(cells)
            continue
        records.append(
            {key: c for n, c in zip(names, cells, strict=False) if (key := COLUMNS.get(n))}
        )
    return records if names is not None else None


def _keep(records: Iterable[dict[str, Any]], floor: str) -> list[dict[str, Any]]:
    rows = (_row(record) for record in records)
    return [row for row in rows if row and row["notice_date"] >= floor]


def _decode(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def parse_csv(data: bytes, since: dt.date | None = None) -> list[dict[str, Any]]:
    """Rows from this year's CSV; with `since`, those received from it."""
    text = _decode(data)
    if text.lstrip().startswith("<"):
        raise ValueError(f"Not a CSV (it starts {text[:40]!r}): is this Kentucky's WARN report?")
    records = _records(csv.reader(io.StringIO(text, newline="")))
    if records is None:
        raise ValueError("No 'Date Received' and company columns in Kentucky's WARN report")
    return _keep(records, since.isoformat() if since else "")


def parse_workbook(data: bytes, since: dt.date | None = None) -> list[dict[str, Any]]:
    """Rows from the prior years' workbook, sheet by sheet; with `since`, those received from it."""
    if not data.startswith(b"PK"):
        raise ValueError(
            f"Not a workbook (it starts {data[:40]!r}): is this Kentucky's prior years' notices?"
        )
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", category=UserWarning, module="openpyxl")
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    floor = since.isoformat() if since else ""
    rows: list[dict[str, Any]] = []
    found = False
    for sheet in workbook.worksheets:
        named = _SHEET_YEAR.fullmatch(sheet.title)
        if named and since and int(named.group(1)) < since.year:
            found = True  # an old year's sheet: not read, but the workbook is the right one
            continue
        records = _records(sheet.iter_rows(values_only=True, max_col=MAX_COLUMNS))
        if records is not None:
            found = True
            rows.extend(_keep(records, floor))
    if not found:
        raise ValueError("No sheet with 'Date Received' and company columns in Kentucky's workbook")
    return rows


def parse(data: bytes, since: dt.date | None = None) -> list[dict[str, Any]]:
    """Rows from either file, told apart by their first bytes."""
    return parse_workbook(data, since) if data.startswith(b"PK") else parse_csv(data, since)


def merge(current: list[dict[str, Any]], prior: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """This year's rows, then the prior years' rows of notices the CSV does not have."""
    known = {row["notice_ref"] for row in current}
    return current + [row for row in prior if row["notice_ref"] not in known]


class _Links(HTMLParser):
    """Every link of a page as (href, its text)."""

    def __init__(self) -> None:
        super().__init__()
        self.links: list[tuple[str, str]] = []
        self._href: str | None = None
        self._label: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a":
            self._close()
            self._href = dict(attrs).get("href") or None
            self._label = []

    def handle_data(self, data: str) -> None:
        if self._href is not None:
            self._label.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "a":
            self._close()

    def _close(self) -> None:
        if self._href is not None:
            self.links.append((self._href, _text(" ".join(self._label))))
        self._href = None


def find(html: str, base: str = PAGE) -> tuple[str, str]:
    """The addresses of this year's CSV and the prior years' workbook, from the page's links.

    The CSV is the link to a .csv about WARN notices; the workbook the link
    to an .xlsx about WARN notices that says "prior".
    """
    parser = _Links()
    parser.feed(html)
    parser.close()
    current = prior = None
    for href, label in parser.links:
        link = urljoin(base, href.strip())
        path, words = urlsplit(link).path.lower(), f"{href} {label}".lower()
        if "warn" not in words:
            continue
        if path.endswith(".csv"):
            current = current or link
        elif path.endswith(".xlsx") and "prior" in words:
            prior = prior or link
    if not current or not prior:
        missing = "this year's CSV" if not current else "the prior years' workbook"
        raise ValueError(f"No link to {missing} of WARN notices on {base}")
    for link in (current, prior):
        if urlsplit(link).hostname != urlsplit(base).hostname:
            raise ValueError(f"The WARN link on {base} leads off the agency's site: {link}")
    return current, prior


def _since() -> dt.date:
    """1 January of the year before the current one."""
    return dt.date(dt.datetime.now(dt.UTC).year - HISTORY_YEARS, 1, 1)


def load(
    url: str | None = None, file: str | Path | None = None
) -> tuple[list[dict[str, Any]], str]:
    """The notices' rows and where they came from.

    A saved file (the CSV or the workbook) is read whole. A given `url` is
    one of the two files, read from 1 January of last year. Otherwise both
    files the page links are read from that day and merged.
    """
    if file:
        return parse(Path(file).read_bytes()), str(file)
    since = _since()
    headers = {"User-Agent": fetch.USER_AGENT}
    with httpx.Client(headers=headers, timeout=fetch.TIMEOUT, follow_redirects=True) as http:
        if url:
            res = http.get(url, headers={"Accept": f"text/csv, {XLSX}, */*;q=0.1"})
            res.raise_for_status()
            return parse(res.content, since), url
        page = http.get(PAGE, headers={"Accept": "text/html"})
        page.raise_for_status()
        current, prior = find(page.text, str(page.url))
        time.sleep(DELAY)
        report = http.get(current, headers={"Accept": "text/csv, */*;q=0.1"})
        report.raise_for_status()
        time.sleep(DELAY)
        book = http.get(prior, headers={"Accept": f"{XLSX}, */*;q=0.1"})
        book.raise_for_status()
    rows = merge(parse_csv(report.content, since), parse_workbook(book.content, since))
    return rows, f"{current} and {prior}"
