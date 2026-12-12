"""South Dakota: the Department of Labor and Regulation's list of WARN notices received.

The department lists the notices it has received in one table on its WARN
page on dlr.sd.gov, written by hand, newest first for the most part, going
back to 2007 (80 records when this was written). The whole list is one
page, so a run is one request; only the records dated on or after 1 January
of the year before are kept. The records are not strictly in date order, so
every one is looked at. `read(since=None)` keeps them all.

The host serves no robots.txt (it answers 404).

Each record is one notice, or one worksite of it:

    Company
    Location              typed freely: one town most often, but also lists
                          ("Rapid City, Sioux Falls", "Aberdeen/Sioux
                          Falls/Yankton"), "Nationwide", "South Dakota",
                          "n/a" and a town in another state. One town is
                          stored as the city; anything else is kept as typed
                          in the address
    Date Received         the day the state received the notice, which is
                          the notice date here (the state publishes no other)
    Employees Affected    "53", "2 (South Dakota)", "324 (11 reside in South
                          Dakota)", "1-5", or nothing: the leading number is
                          kept, which for a nationwide notice may count
                          workers outside the state

The table says nothing of the layoff date, of closure or layoff, of county
or of industry.

South Dakota issues no notice number, so the notice is the company and the
date received, as for Ohio and Washington: a company that files for two
towns on one day has two records and one notice. Nothing in the table marks
an amended notice; a company's later filing has its own date and is a notice
of its own. The department edits the page by hand; an edit to a record
becomes a further row of the same notice.

The company name links to the notice itself, a PDF. The link is not stored
and the PDFs are never read: they carry the names and phone numbers of the
employer's contacts.
"""

from __future__ import annotations

import datetime as dt
import logging
import re
from pathlib import Path
from typing import Any

import httpx

from warnbot import fetch
from warnbot.sources import _table

log = logging.getLogger(__name__)

STATE = "SD"
PAGE = "https://dlr.sd.gov/workforce_services/businesses/warn_notices.aspx"
HISTORY_YEARS = 1  # whole years kept before the current one

# Table heading (lower case) -> what it holds.
COLUMNS = {
    "company": "company",
    "location": "location",
    "date received": "notice_date",
    "employees affected": "employees",
}
REQUIRED = ("company", "date received")

_DATE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")
_IN_STATE = re.compile(r",\s+(?:SD|South Dakota)\.?$", re.IGNORECASE)
# Locations that are not one town: lists, and words for everywhere.
_NOT_A_CITY = re.compile(
    r"[,/&;]|\b(?:and|or|statewide|nationwide|various|multiple|several|locations?"
    r"|sites?|remote|south dakota)\b",
    re.IGNORECASE,
)
_BLANK = {"", "n/a", "tba", "tbd", "unknown"}


def _date(value: str) -> str | None:
    """The first 'M/D/YYYY' in the text, as an ISO date."""
    match = _DATE.search(value)
    if not match:
        return None
    month, day, year = (int(part) for part in match.groups())
    try:
        return dt.date(year, month, day).isoformat()
    except ValueError:
        return None


def _int(value: str) -> int | None:
    """'53' and '324 (11 reside in South Dakota)' -> 53 and 324."""
    match = re.match(r"\s*(\d[\d,]*)", value)
    return int(match.group(1).replace(",", "")) if match else None


def _place(location: str) -> tuple[str | None, str]:
    """(city, address) from the location.

    'Sioux Falls' is a city. A location that is not one town ('Rapid City,
    Sioux Falls', 'Nationwide') is kept as typed in the address.
    """
    place = _IN_STATE.sub("", location).strip(" ,.")
    if place.lower() in _BLANK:
        return None, ""
    if _NOT_A_CITY.search(place):
        return None, location
    return place, ""


def parse(html: str) -> list[dict[str, Any]]:
    """Rows from the page, every year of it; records without a company or a date are skipped."""
    headings, records = _table.read(html, "date received")
    missing = [name for name in REQUIRED if name not in headings]
    if missing:
        raise ValueError(f"South Dakota's WARN table lacks column(s): {', '.join(missing)}")
    unknown = sorted({name for name in headings if name} - set(COLUMNS))
    if unknown:
        log.warning("Unrecognised South Dakota column(s), ignored: %s", ", ".join(unknown))
    rows: list[dict[str, Any]] = []
    for cells in records:
        record = {COLUMNS[n]: c for n, c in zip(headings, cells, strict=False) if n in COLUMNS}
        company = record.get("company", "")
        notice_date = _date(record.get("notice_date", ""))
        if not company or not notice_date:
            continue
        city, address = _place(record.get("location", ""))
        rows.append(
            {
                "state": STATE,
                "county": "",
                "notice_date": notice_date,
                "processed_date": None,
                "effective_date": None,
                "company": company,
                "layoff_closure": "",
                "employees": _int(record.get("employees", "")),
                "address": address,
                "industry": None,
                "city": city,
                "region": None,
                # No notice number is issued, and a filing for two towns is
                # a record for each: the filing is the company and the date
                # the state received it.
                "notice_ref": f"{company} | {notice_date}",
            }
        )
    return rows


def _since() -> dt.date:
    """1 January of the year before the current one."""
    return dt.date(dt.datetime.now(dt.UTC).year - HISTORY_YEARS, 1, 1)


def read(since: dt.date | None, url: str = PAGE) -> list[dict[str, Any]]:
    """Rows received on or after `since` (every row for None), in one request."""
    headers = {"User-Agent": fetch.USER_AGENT, "Accept": "text/html"}
    with httpx.Client(headers=headers, timeout=fetch.TIMEOUT, follow_redirects=True) as http:
        res = http.get(url)
        res.raise_for_status()
        rows = parse(res.text)
    floor = since.isoformat() if since else ""
    return [row for row in rows if row["notice_date"] >= floor]


def load(
    url: str | None = None, file: str | Path | None = None
) -> tuple[list[dict[str, Any]], str]:
    """The list's rows and where they came from (a saved page, read whole, or the page's URL)."""
    if file:
        return parse(Path(file).read_text(encoding="utf-8")), str(file)
    origin = url or PAGE
    return read(_since(), origin), origin
