"""Alabama: the Department of Workforce's WARN list.

The Rapid Response team's WARN list on workforce.alabama.gov is a table of
every notice since 1998. Above it the page says: "Data aggregation services
should use the CSV data feed instead of scraping the HTML of this page to
avoid being blocked. Data is typically updated once per day at most." So the
page is never read; this source reads the feed, a CSV at a fixed address on
the same host, in one request. Once a day is as often as it is worth asking.

On 2026-12-16 and 18 the feed's address answered 200 with no record in it;
what it did send was not kept. An empty answer is therefore asked for once
more, a minute later. Any other text without records may be a block or an
error page, so it is not asked again: the run fails, and says what came.

The feed has no header row and cannot be filtered: it is the whole history,
about a thousand records in under 100 kB, newest first. A run keeps the
records reported on or after 1 January of the year before and drops the
rest; `parse(text)` alone reads them all. The eight fields, by position
(the names are the page's table headings, which has the same records
without the first and last field):

    1  the notice's ID                  "AL202600019"; older ones "S-9-1803"
    2  Closing or Layoff                "Closure" or "Layoff"; "Closing *" and
                                        "Layoff *" up to early 2020
    3  Initial Report Date              MM/DD/YYYY; the notice date here
    4  Planned Starting Date            MM/DD/YYYY; the effective date
    5  Company
    6  City                             sometimes empty or "Statewide"
    7  Planned # of Affected Employees
    8  a running number                 not stored

The ID is the notice_ref. A notice that covers several sites is one record
per city with the same ID (and the same running number), so those are one
notice; the company's name is not always typed the same on each. The year
in an ID is not the calendar year of the report: AL2025... runs from July
2025 to June 2026. Nothing marks an amended notice.

Commas inside a company's name have been taken out and left a gap ("BEST
Crowd Management  Inc."); runs of spaces are closed up. The type is kept as
published, asterisk included: the page does not say what it means. Alabama
gives no county, address, industry or region, and the feed holds no contact
details.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import logging
import re
import time
from pathlib import Path
from typing import Any

import httpx

from warnbot import fetch

log = logging.getLogger(__name__)

STATE = "AL"
PAGE = "https://workforce.alabama.gov/warn-list/"
FEED = "https://workforce.alabama.gov/documents/warn-list/"
HISTORY_YEARS = 1  # whole years kept before the current one
EMPTY_WAIT = 60  # seconds before asking again after an empty answer
FIELDS = 8  # a record's length; there is no header row to check instead

_DATE = re.compile(r"(\d{1,2})/(\d{1,2})/(\d{4})")


def _text(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def _date(value: str) -> str | None:
    """'12/08/2026' -> '2026-12-08'."""
    match = _DATE.fullmatch(value.strip())
    if not match:
        return None
    month, day, year = (int(part) for part in match.groups())
    try:
        return dt.date(year, month, day).isoformat()
    except ValueError:
        return None


def _int(value: str) -> int | None:
    match = re.fullmatch(r"\s*(\d[\d,]*)\s*", value)
    return int(match.group(1).replace(",", "")) if match else None


def parse(text: str, since: dt.date | None = None) -> list[dict[str, Any]]:
    """Rows from the feed's text, reported on or after `since` (every row for None).

    Records without an ID, a company or a report date are skipped. Text that
    is not the feed (no record of eight fields with a date in the third) is
    refused, since there is no header row to tell by.
    """
    floor = since.isoformat() if since else ""
    rows: list[dict[str, Any]] = []
    records = odd = 0
    for cells in csv.reader(io.StringIO(text.lstrip("﻿"))):
        if not any(cell.strip() for cell in cells):
            continue
        if len(cells) != FIELDS:
            odd += 1
            continue
        ref, kind, reported, starting, company, city, employees, _ = cells
        notice_date = _date(reported)
        if notice_date is None:
            odd += 1
            continue
        records += 1
        ref, company = _text(ref), _text(company)
        if not ref or not company or notice_date < floor:
            continue
        rows.append(
            {
                "state": STATE,
                "county": "",
                "notice_date": notice_date,
                "processed_date": None,
                "effective_date": _date(starting),
                "company": company,
                "layoff_closure": _text(kind),
                "employees": _int(employees),
                "address": "",
                "industry": None,
                "city": _text(city) or None,
                "region": None,
                "notice_ref": ref,  # the agency's own ID; one per notice, not per site
            }
        )
    if not records:
        raise ValueError(
            f"No record of {FIELDS} fields with a report date in the Alabama WARN feed"
        )
    if odd:
        log.warning("Passed over %d Alabama record(s) not in the feed's shape", odd)
    return rows


def _since() -> dt.date:
    """1 January of the year before the current one."""
    return dt.date(dt.datetime.now(dt.UTC).year - HISTORY_YEARS, 1, 1)


def _received(res: httpx.Response) -> str:
    """What an answer was, in a few words, for the failure message."""
    kind = res.headers.get("content-type", "no content type")
    start = _text(res.text)[:120]
    return f"{len(res.content)} bytes, {kind}" + (f", beginning {start!r}" if start else "")


def load(
    url: str | None = None, file: str | Path | None = None
) -> tuple[list[dict[str, Any]], str]:
    """The feed's recent rows and where they came from (a saved CSV, or the feed's URL)."""
    if file:
        return parse(Path(file).read_text(encoding="utf-8-sig"), _since()), str(file)
    origin = url or FEED
    headers = {"User-Agent": fetch.USER_AGENT, "Accept": "text/csv"}
    with httpx.Client(headers=headers, timeout=fetch.TIMEOUT, follow_redirects=True) as http:
        res = http.get(origin)
        res.raise_for_status()
        if not res.content.strip():
            log.warning("The Alabama feed came empty; asking once more in %d s", EMPTY_WAIT)
            time.sleep(EMPTY_WAIT)
            res = http.get(origin)
            res.raise_for_status()
    try:
        return parse(res.content.decode("utf-8-sig"), _since()), origin
    except ValueError as error:
        raise ValueError(f"{error}; got {_received(res)}") from error
