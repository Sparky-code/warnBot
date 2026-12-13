"""Massachusetts: the MassHire Department of Career Services' WARN reports.

The department (Executive Office of Labor and Workforce Development) keeps
one page on mass.gov. Its "WARN Tracker" table is drawn from a CSV on
mass.gov that holds the current fiscal year (from 1 July) and is replaced
every week under a new name, so the page is read first to find it. Earlier
fiscal years are workbooks linked from the same page ("FY26 WARN Report"),
one sheet each. A run reads the page, the CSV and the workbooks of the
fiscal years that reach back to 1 January of last year: four requests at
most, none of them followed through a redirect (robots.txt closes the
site's raw document folders, and the addresses the page gives answer
directly). Rows received before that 1 January are left out.

The CSV and the workbooks have the same columns, and each record is one
worksite of a notice:

    RECEIVED                 the day the state received the notice; stored as
                             the notice date and the processed date (no other
                             date of the notice is published)
    EMPLOYER                 the company, at times with "*Updated*" in front
                             or "(Updated)" behind
    CITY/TOWN                "Boston, MA", "Worcester and Leominster, MA" or
                             "Statewide"; stored as the city without ", MA"
    REGION                   the workforce region, as typed
    DATE(S) OF LAYOFFS       one date, a range, a list or words ("Spring
                             2025"); the first date is kept
    # EMPLOYEES IMPACTED     "87", or "300 (total locations)" on the first of
                             a notice's sites; the leading number is kept

The reports are typed by hand: dates come as dates or as text, the CSV is
in Windows-1252, and a record with no received date is skipped. There is
no county, address, industry or type of layoff, and no contact details.

Massachusetts issues no notice number, so a notice is the company and the
day it was received, which keeps the sites of one filing together. An
update is listed as a record of its own with its own received date. It is
stored without the label in the company, with "Updated" as its
layoff_closure, and under the notice_ref of the notice it updates: the
latest earlier record of the same company (as company.company_key reads
the name) in the same city or town, or failing that in any, followed back
through earlier updates to the original. Only records from 1 July of the
year before the update's are looked at, which is what every run that still
reports the update has read, so the reference never changes between runs;
an update whose original is older than that starts a notice of its own.
"""

from __future__ import annotations

import csv
import datetime as dt
import html
import io
import logging
import re
import time
from pathlib import Path
from typing import Any

import httpx
from openpyxl import load_workbook

from warnbot import fetch
from warnbot.company import company_key

log = logging.getLogger(__name__)

STATE = "MA"
PAGE = (
    "https://www.mass.gov/info-details/"
    "worker-adjustment-and-retraining-notification-act-warn-layoff-and-closure-updates"
)
HISTORY_YEARS = 1  # whole years read before the current one
DELAY = 1  # seconds between requests; robots.txt sets no crawl delay

# Column (lower case) -> what it holds.
COLUMNS = {
    "received": "received",
    "employer": "company",
    "city/town": "city",
    "region": "region",
    "date(s) of layoffs": "effective_date",
    "# employees impacted": "employees",
}
REQUIRED = ("received", "employer")

_DATE = re.compile(r"\b(\d{1,2})[/-](\d{1,2})[/-](\d{4}|\d{2})\b")
_UPDATED = re.compile(r"^\s*\*+\s*updated?\s*\*+\s*|\s*\(\s*updated?\s*\)\s*$", re.IGNORECASE)
_IN_STATE = re.compile(r"\s*,?\s*\bMA$")
_LINK = re.compile(r'<a\b[^>]*\bhref="([^"]+)"[^>]*>\s*([^<]*)', re.IGNORECASE)
_FISCAL_YEAR = re.compile(r"FY\s*(\d{4}|\d{2})\s+WARN\s+Report", re.IGNORECASE)


def _text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value)).strip() if value is not None else ""


def _date(value: Any) -> dt.date | None:
    """A date cell, or the first 'M/D/YYYY' (or 'M/D/YY') in the text."""
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    match = _DATE.search(_text(value))
    if not match:
        return None
    month, day, year = (int(part) for part in match.groups())
    try:
        return dt.date(year + 2000 if year < 100 else year, month, day)
    except ValueError:
        return None


def _iso(value: dt.date | None) -> str | None:
    return value.isoformat() if value else None


def _int(value: Any) -> int | None:
    """87, '87' and '300 (total locations)' -> 87, 87 and 300; 'min. 1 - max. 10' -> None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return int(value) if value == int(value) else None
    match = re.match(r"(\d[\d,]*)", _text(value))
    return int(match.group(1).replace(",", "")) if match else None


def _lines(data: bytes) -> list[list[list[Any]]]:
    """The file's tables, each a list of lines: a workbook's sheets, or the one CSV."""
    if data.startswith(b"PK"):
        book = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        return [[list(line) for line in sheet.iter_rows(values_only=True)] for sheet in book]
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252")
    return [[list(line) for line in csv.reader(io.StringIO(text))]]


def _records(data: bytes) -> list[dict[str, Any]]:
    """One file's records, each with its company, received date and whether it is an update."""
    records: list[dict[str, Any]] = []
    found = False
    for lines in _lines(data):
        names: list[str] | None = None
        for cells in lines:
            if names is None:
                if cells and _text(cells[0]).lower() == "received":
                    names = [_text(cell).lower() for cell in cells]
                continue
            record = {COLUMNS[n]: c for n, c in zip(names, cells, strict=False) if n in COLUMNS}
            filed = _text(record.get("company"))
            if not filed:
                continue
            record["received"] = _date(record.get("received"))
            if record["received"] is None:
                log.warning("Massachusetts record without a received date skipped: %s", filed)
                continue
            record["company"] = _UPDATED.sub("", filed).strip() or filed
            record["updated"] = record["company"] != filed
            record["city"] = _IN_STATE.sub("", _text(record.get("city")))
            record["key"] = company_key(record["company"])
            records.append(record)
        if names is None:
            continue
        found = True
        missing = [name for name in REQUIRED if name not in names]
        if missing:
            raise ValueError(f"Massachusetts' WARN report lacks column(s): {', '.join(missing)}")
        unknown = sorted({name for name in names if name} - set(COLUMNS))
        if unknown:
            log.warning("Unrecognised Massachusetts column(s), ignored: %s", ", ".join(unknown))
    if not found:
        raise ValueError(f"No WARN report (a RECEIVED column) in the file: is it one of {PAGE}?")
    return records


def _original(record: dict[str, Any], records: list[dict[str, Any]]) -> dict[str, Any]:
    """The record an update goes back to (see the module docstring); itself if there is none."""
    first = dt.date(record["received"].year - 1, 7, 1)
    current = record
    while current["updated"]:
        earlier = [
            r
            for r in records
            if r["key"] == current["key"]
            and first <= r["received"]
            and (
                r["received"] < current["received"]
                or (r["received"] == current["received"] and not r["updated"])
            )
        ]
        if not earlier:
            break
        here = [r for r in earlier if r["city"].lower() == current["city"].lower()]
        current = max(here or earlier, key=lambda r: (r["received"], not r["updated"]))
    return current


def parse(*files: bytes, since: dt.date | None = None) -> list[dict[str, Any]]:
    """Rows from the reports' bytes (CSV or workbook), newest report first.

    The reports are read together so that an update finds its notice in an
    earlier one. With `since`, rows received before it are left out.
    """
    records = [record for data in files for record in _records(data)]
    rows: list[dict[str, Any]] = []
    for record in records:
        if since and record["received"] < since:
            continue
        original = _original(record, records)
        received = record["received"].isoformat()
        city = record["city"]
        rows.append(
            {
                "state": STATE,
                "county": "",
                "notice_date": received,
                "processed_date": received,
                "effective_date": _iso(_date(record.get("effective_date"))),
                "company": record["company"],
                "layoff_closure": "Updated" if record["updated"] else "",
                "employees": _int(record.get("employees")),
                "address": "",
                "industry": None,
                "city": None if city.lower() in ("", "statewide") else city,
                "region": _text(record.get("region")) or None,
                # No notice ID is published: a filing is the company and the day received.
                "notice_ref": f"{original['company']} | {original['received'].isoformat()}",
            }
        )
    return rows


def links(page: str, year: int) -> list[str]:
    """Addresses of the current CSV and of the workbooks for fiscal years ending in `year` on."""
    found = [(html.unescape(href), _text(label)) for href, label in _LINK.findall(page)]
    current = [
        href for href, _ in found if href.lower().endswith(".csv") and "warn" in href.lower()
    ]
    if not current:
        raise ValueError(f"No WARN report CSV linked from {PAGE}")
    earlier: list[str] = []
    for href, label in found:
        named = _FISCAL_YEAR.match(label)
        if named and int(named.group(1)) % 100 >= year % 100 and href not in earlier:
            earlier.append(href)
    return [current[0], *earlier]


def _since() -> dt.date:
    """The first day a run reads back to."""
    return dt.date(dt.datetime.now(dt.UTC).year - HISTORY_YEARS, 1, 1)


def load(
    url: str | None = None, file: str | Path | None = None
) -> tuple[list[dict[str, Any]], str]:
    """The reports' rows and where they came from (a saved report, a report's URL, or the page)."""
    if file:
        return parse(Path(file).read_bytes()), str(file)
    headers = {"User-Agent": fetch.USER_AGENT}
    # Redirects are not followed: one could lead into a folder robots.txt closes.
    with httpx.Client(headers=headers, timeout=fetch.TIMEOUT, follow_redirects=False) as http:
        if url:
            res = http.get(url)
            res.raise_for_status()
            return parse(res.content), url
        since = _since()
        res = http.get(PAGE)
        res.raise_for_status()
        files: list[bytes] = []
        for address in links(res.text, since.year):
            time.sleep(DELAY)
            res = http.get(address)
            res.raise_for_status()
            files.append(res.content)
    return parse(*files, since=since), PAGE
