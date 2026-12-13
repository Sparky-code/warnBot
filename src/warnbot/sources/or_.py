"""Oregon: the Higher Education Coordinating Commission's WARN listings.

The Office of Workforce Investments, in the Higher Education Coordinating
Commission, takes Oregon's WARN notices. Its WARN page on oregon.gov links
to the list, kept in the commission's own system on ccwd.hecc.oregon.gov:
20 notices a page, newest first (by tracking number, so the dates are
nearly but not quite in order). A run reads page 1, 2, ... a second apart
until a page's oldest notice is from before 1 January of the year before,
or there is no next page, and keeps the notices from that day on (about
five pages). The host has no robots.txt (404). It did not answer requests
from outside the United States and answers GitHub's runners.

Each record is one notice:

    Track #             the commission's number for the notice
    Notification Date   "12/8/2026 12:00:00 AM"; the time is always midnight
    Layoff Type         "Large Layoff - 10 or more workers", "Small Layoff 1 -
                        10 workers" (an en dash), "Reduction", "Permanent closure",
                        "Temporary Layoff" or "Other"
    Count               the workers affected
    Employer            the company
    City                the employer's town: an Oregon town as a name alone
                        ("Portland"), anywhere else with its state
                        ("Sumner, WA")
    NoticeLink          the notice itself (a file per notice, not read: it
                        carries contact details)

Oregon lists notices below the WARN Act's threshold too ("Small Layoff",
and some others with a count of one to nine), and they are kept: they are
the state's own record of the notices it received.

The track number is the notice_ref. An Oregon town is stored as the city
(an Oregon town typed with ", OR" loses it); a town in another state, which
is where the employer is, not necessarily where the layoff is, is kept as
typed in the address. The layoff type is stored as typed. The list has no
county, effective date or industry (its search form filters by county, but
the table does not show one).
"""

from __future__ import annotations

import datetime as dt
import logging
import re
import time
from pathlib import Path
from typing import Any

import httpx

from warnbot import fetch
from warnbot.sources import _table

log = logging.getLogger(__name__)

STATE = "OR"
PAGE = "https://www.oregon.gov/highered/about/workforce/pages/warn.aspx"
LIST = "https://ccwd.hecc.oregon.gov/Layoff/WARN"  # ?page=N, 20 notices a page
HISTORY_YEARS = 1  # whole years kept before the current one
DELAY = 1  # seconds between pages; the host has no robots.txt
MAX_PAGES = 30  # far above the five or so a run needs; reaching it means paging went wrong

REQUIRED = ("track #", "notification date", "employer")
_DATE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")
_ELSEWHERE = re.compile(r"^(.*\S)\s*,\s*([A-Za-z]{2})$")  # "Sumner, WA"
_NEXT = re.compile(r"<a\b[^>]*\bhref=[^>]*\brel=\"next\"|<a\b[^>]*\brel=\"next\"[^>]*\bhref=")


def _date(value: str) -> str | None:
    """'12/8/2026 12:00:00 AM' -> '2026-12-08'."""
    match = _DATE.search(value)
    if not match:
        return None
    month, day, year = (int(part) for part in match.groups())
    try:
        return dt.date(year, month, day).isoformat()
    except ValueError:
        return None


def _int(value: str) -> int | None:
    match = re.match(r"\s*(\d[\d,]*)", value)
    return int(match.group(1).replace(",", "")) if match else None


def _place(value: str) -> tuple[str | None, str]:
    """(city, address): an Oregon town is the city, anywhere else the address."""
    match = _ELSEWHERE.match(value)
    if not match:
        return (value or None), ""
    if match.group(2).upper() == "OR":
        return match.group(1), ""
    return None, value


def parse(html: str) -> list[dict[str, Any]]:
    """Rows from one page of the list; records without an employer or a date are skipped."""
    headings, records = _table.read(html, "track #")
    missing = [name for name in REQUIRED if name not in headings]
    if missing:
        raise ValueError(f"Oregon's WARN list lacks column(s): {', '.join(missing)}")
    rows: list[dict[str, Any]] = []
    for cells in records:
        record = dict(zip(headings, cells, strict=False))
        company = record.get("employer", "")
        notice_date = _date(record.get("notification date", ""))
        if not company or not notice_date:
            continue
        city, address = _place(record.get("city", ""))
        track = record.get("track #", "")
        rows.append(
            {
                "state": STATE,
                "county": "",
                "notice_date": notice_date,
                "processed_date": None,
                "effective_date": None,
                "company": company,
                "layoff_closure": record.get("layoff type", ""),
                "employees": _int(record.get("count", "")),
                "address": address,
                "industry": None,
                "city": city,
                "region": None,
                "notice_ref": track or f"{company} | {notice_date}",
            }
        )
    return rows


def _has_next(html: str) -> bool:
    """Whether the pager offers a next page (on the last page its arrow is not a link)."""
    return bool(_NEXT.search(html))


def _since() -> dt.date:
    """1 January of the year before the current one."""
    return dt.date(dt.datetime.now(dt.UTC).year - HISTORY_YEARS, 1, 1)


def load(
    url: str | None = None, file: str | Path | None = None
) -> tuple[list[dict[str, Any]], str]:
    """The notices since `_since()` and where they came from (a saved page, or page 1).

    A saved page gives every row on it.
    """
    if file:
        return parse(Path(file).read_text(encoding="utf-8")), str(file)
    base = url or LIST
    floor = _since().isoformat()
    rows: list[dict[str, Any]] = []
    origin = ""
    headers = {"User-Agent": fetch.USER_AGENT, "Accept": "text/html"}
    with httpx.Client(headers=headers, timeout=fetch.TIMEOUT, follow_redirects=True) as http:
        for number in range(1, MAX_PAGES + 1):
            if number > 1:
                time.sleep(DELAY)
            res = http.get(base, params={"page": number})
            res.raise_for_status()
            origin = origin or str(res.request.url)
            found = parse(res.text)
            rows.extend(row for row in found if row["notice_date"] >= floor)
            if not found or min(row["notice_date"] for row in found) < floor:
                break
            if not _has_next(res.text):
                break
        else:
            raise ValueError(f"Oregon's WARN list ran past {MAX_PAGES} pages at {base}")
    return rows, origin
