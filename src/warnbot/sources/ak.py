"""Alaska: the Department of Labor and Workforce Development's list of WARN notices filed.

The department's rapid response team files the notices it receives on one
page of jobs.alaska.gov, a plain table written by hand, newest first, going
back to 2006 (66 records when this was written). The whole list is one small
page, so a run is one request; only the records dated on or after 1 January
of the year before are kept, which is a handful: Alaska sees a few notices
a year. `read(since=None)` keeps them all.

The site's robots.txt disallows a few housekeeping directories to every bot
and nothing else; it sets no crawl delay. (It answers 406 to a request that
accepts only text/html.)

Each record is one worksite of a notice:

    Company
    Location              typed freely: one town most often, but also lists
                          ("Anchorage, Juneau, and Fairbanks"), "Statewide",
                          "North Slope" and a store's street. One town is
                          stored as the city and a borough as the county;
                          anything else is kept as typed in the address
    Notice Date           "07/06/26", "6/2/25" or "12/10/2024", once with an
                          asterisk after it
    Layoff Date           a date, or text: "Begins 7/7/25 and will be
                          staggered ...", "4/7/20 to 5/31/20", "June-August
                          2023", "Varied". The first full date is kept
    Employees Affected    "160", "1,234", "1 Alaska Worker", "Up to 300",
                          "TBA": the first number is kept
    Notes                 a word or two on the kind or the cause ("Closure",
                          "Loss of Contract", "COVID-19; permanent"), stored
                          as typed where other states have layoff or closure

Alaska issues no notice number, so the notice is the company and the notice
date, as for Ohio and Maryland: a company that files for three stores on one
day has three records and one notice. Nothing in the table marks an amended
notice. The department edits the page by hand; an edit to a record becomes a
further row of the same notice.

The company name links to the notice itself, a PDF. The link is not stored
and the PDFs are never read: they carry the names and phone numbers of the
employer's contacts. There is no county column, industry or region.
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

STATE = "AK"
PAGE = "https://jobs.alaska.gov/RR/WARN_notices.htm"
HISTORY_YEARS = 1  # whole years kept before the current one

# Table heading (lower case) -> what it holds.
COLUMNS = {
    "company": "company",
    "location": "location",
    "notice date": "notice_date",
    "layoff date": "effective_date",
    "employees affected": "employees",
    "notes": "notes",
}
REQUIRED = ("company", "notice date")

_DATE = re.compile(r"(?<![\d/])(\d{1,2})/(\d{1,2})/(\d{4}|\d{2})(?![\d/])")
_IN_STATE = re.compile(r",?\s+(?:AK|Alaska)\.?$", re.IGNORECASE)
_BOROUGH = re.compile(r"[A-Za-z-]+(?: [A-Za-z-]+)? Borough", re.IGNORECASE)
# Locations that are not one town: lists, regions, a street, and words for everywhere.
_NOT_A_CITY = re.compile(
    r"[,/&;]|\b(?:and|or|on|statewide|nationwide|various|multiple|several|locations?"
    r"|sites?|remote|communities|slope|peninsula|mat-su)\b",
    re.IGNORECASE,
)
_BLANK = {"", "n/a", "tba", "tbd", "unknown"}


def _date(value: str) -> str | None:
    """The first 'M/D/YY' or 'M/D/YYYY' in the text, as an ISO date.

    A year of two digits is in this century: the list begins in 2006.
    """
    match = _DATE.search(value)
    if not match:
        return None
    month, day, year = (int(part) for part in match.groups())
    try:
        return dt.date(year + 2000 if year < 100 else year, month, day).isoformat()
    except ValueError:
        return None


def _int(value: str) -> int | None:
    """'1,234', '1 Alaska Worker' and 'Up to 300' -> 1234, 1 and 300."""
    match = re.search(r"\d[\d,]*", value)
    return int(match.group().replace(",", "")) if match else None


def _place(location: str) -> tuple[str | None, str, str]:
    """(city, county, address) from the location.

    'Clear, AK' is a city and 'Matanuska-Susitna Borough' a county. A
    location that is not one town is kept as typed in the address.
    """
    place = _IN_STATE.sub("", location).strip(" ,.")
    if place.lower() in _BLANK:
        return None, "", ""
    if _BOROUGH.fullmatch(place):
        return None, place, ""
    if _NOT_A_CITY.search(place):
        return None, "", location
    return place, "", ""


def parse(html: str) -> list[dict[str, Any]]:
    """Rows from the page, every year of it; records without a company or a date are skipped."""
    headings, records = _table.read(html, "notice date")
    missing = [name for name in REQUIRED if name not in headings]
    if missing:
        raise ValueError(f"Alaska's WARN table lacks column(s): {', '.join(missing)}")
    unknown = sorted({name for name in headings if name} - set(COLUMNS))
    if unknown:
        log.warning("Unrecognised Alaska column(s), ignored: %s", ", ".join(unknown))
    rows: list[dict[str, Any]] = []
    for cells in records:
        record = {COLUMNS[n]: c for n, c in zip(headings, cells, strict=False) if n in COLUMNS}
        company = record.get("company", "")
        notice_date = _date(record.get("notice_date", ""))
        if not company or not notice_date:
            continue
        city, county, address = _place(record.get("location", ""))
        rows.append(
            {
                "state": STATE,
                "county": county,
                "notice_date": notice_date,
                "processed_date": None,
                "effective_date": _date(record.get("effective_date", "")),
                "company": company,
                "layoff_closure": record.get("notes", ""),
                "employees": _int(record.get("employees", "")),
                "address": address,
                "industry": None,
                "city": city,
                "region": None,
                # No notice number is issued, and a filing for several
                # worksites is a record for each: the filing is the company
                # and the notice date.
                "notice_ref": f"{company} | {notice_date}",
            }
        )
    return rows


def _since() -> dt.date:
    """1 January of the year before the current one."""
    return dt.date(dt.datetime.now(dt.UTC).year - HISTORY_YEARS, 1, 1)


def read(since: dt.date | None, url: str = PAGE) -> list[dict[str, Any]]:
    """Rows dated on or after `since` (every row for None), in one request."""
    headers = {"User-Agent": fetch.USER_AGENT, "Accept": "text/html"}
    with httpx.Client(headers=headers, timeout=fetch.TIMEOUT, follow_redirects=True) as http:
        res = http.get(url)
        res.raise_for_status()
        # The page begins with a byte order mark and names no charset in its headers.
        rows = parse(res.content.decode("utf-8-sig", errors="replace"))
    floor = since.isoformat() if since else ""
    return [row for row in rows if row["notice_date"] >= floor]


def load(
    url: str | None = None, file: str | Path | None = None
) -> tuple[list[dict[str, Any]], str]:
    """The list's rows and where they came from (a saved page, read whole, or the page's URL)."""
    if file:
        return parse(Path(file).read_text(encoding="utf-8-sig")), str(file)
    origin = url or PAGE
    return read(_since(), origin), origin
