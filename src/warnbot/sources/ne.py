"""Nebraska: the Department of Labor's WARN listing.

The Nebraska Department of Labor lists the WARN notices it receives in one
table on dol.nebraska.gov, newest first, about 50 notices back to 2023. A
run reads the page once and keeps the notices from 1 January of the year
before. The host's robots.txt allows the page. It did not answer requests
from outside the United States (the connection timed out) and answers
GitHub's runners.

Each record is one notice:

    Date            the notice date, "10/29/26" or "11/04/2026"
    Company         the company, linking to the notice itself (a file per
                    notice, which is not read: it carries contact details)
    Jobs Affected   a number, sometimes empty
    Location        one town, a list of them ("Lincoln, Omaha"), or "Remote"

Nebraska issues no notice number, so the notice is the company and the
notice date, as for Ohio. One town is stored as the city; a list or
"Remote" is kept as typed in the address. The table has no county,
effective date, type or industry.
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

STATE = "NE"
PAGE = "https://dol.nebraska.gov/ReemploymentServices/LayoffServices/LayoffsAndDownsizingWARN"
HISTORY_YEARS = 1  # whole years kept before the current one

REQUIRED = ("date", "company")
_DATE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4}|\d{2})\b")
_NOT_A_TOWN = re.compile(r"[,/&;]|\b(?:and|remote|statewide|various|multiple)\b", re.IGNORECASE)


def _date(value: str) -> str | None:
    """'10/29/26' and '11/04/2026' -> ISO dates."""
    match = _DATE.search(value)
    if not match:
        return None
    month, day, year = (int(part) for part in match.groups())
    year += 2000 if year < 100 else 0
    try:
        return dt.date(year, month, day).isoformat()
    except ValueError:
        return None


def _int(value: str) -> int | None:
    match = re.match(r"\s*(\d[\d,]*)", value)
    return int(match.group(1).replace(",", "")) if match else None


def parse(html: str) -> list[dict[str, Any]]:
    """Rows from the page; records without a company or a readable date are skipped."""
    headings, records = _table.read(html, "company")
    missing = [name for name in REQUIRED if name not in headings]
    if missing:
        raise ValueError(f"Nebraska's WARN table lacks column(s): {', '.join(missing)}")
    rows: list[dict[str, Any]] = []
    for cells in records:
        record = dict(zip(headings, cells, strict=False))
        company = record.get("company", "")
        notice_date = _date(record.get("date", ""))
        if not company or not notice_date:
            continue
        place = record.get("location", "")
        town = place and not _NOT_A_TOWN.search(place)
        rows.append(
            {
                "state": STATE,
                "county": "",
                "notice_date": notice_date,
                "processed_date": None,
                "effective_date": None,
                "company": company,
                "layoff_closure": "",
                "employees": _int(record.get("jobs affected", "")),
                "address": "" if town else place,
                "industry": None,
                "city": place if town else None,
                "region": None,
                "notice_ref": f"{company} | {notice_date}",
            }
        )
    return rows


def _since() -> dt.date:
    """1 January of the year before the current one."""
    return dt.date(dt.datetime.now(dt.UTC).year - HISTORY_YEARS, 1, 1)


def load(
    url: str | None = None, file: str | Path | None = None
) -> tuple[list[dict[str, Any]], str]:
    """The listing's rows and where they came from (a saved page, or the page's URL)."""
    if file:
        return parse(Path(file).read_text(encoding="utf-8")), str(file)
    origin = url or PAGE
    headers = {"User-Agent": fetch.USER_AGENT, "Accept": "text/html"}
    with httpx.Client(headers=headers, timeout=fetch.TIMEOUT, follow_redirects=True) as http:
        res = http.get(origin)
        res.raise_for_status()
    floor = _since().isoformat()
    return [row for row in parse(res.text) if row["notice_date"] >= floor], origin
