"""Utah: the Department of Workforce Services' WARN notices.

The Department of Workforce Services lists the WARN notices it receives on
one page on jobs.utah.gov, a table a year back to 2009, each under a heading
with its year ("2026", "2025", ...), newest year first. A run reads the page
once and keeps this year's table and last year's, found by their headings;
a page without this year's table yet (early January) gives last year's
alone. The host's robots.txt allows the page. It did not answer requests
from outside the United States and answers GitHub's runners.

Each record is one notice:

    Date of Notice      "10/30/26", now and then "06/2/25" or "08/31//2022"
    Company Name        the company
    Location            one town, a list of them ("Provo and Springville",
                        "St. George, Cedar City, Spanish Fork"), or the
                        whole state ("State of Utah", "Utah", "Statewide")
    Affected Workers    a number, once or twice with a word after it
                        ("645 Revised")

Utah issues no notice number, so the notice is the company and the notice
date, as for Ohio and Nebraska. One town is stored as the city; a list or
the state is kept as typed in the address. The tables have no county,
effective date, type or industry, and hold no contact details (the
department's own contact, under the tables, is not read).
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

STATE = "UT"
PAGE = "https://jobs.utah.gov/employer/business/warnnotices.html"
HISTORY_YEARS = 1  # whole years read before the current one

REQUIRED = ("date of notice", "company name")
_HEADING = re.compile(r"<h([1-6])[^>]*>(.*?)</h\1>", re.IGNORECASE | re.DOTALL)
_TABLE = re.compile(r"<table\b.*?</table>", re.IGNORECASE | re.DOTALL)
_DATE = re.compile(r"\b(\d{1,2})/(\d{1,2})/+(\d{4}|\d{2})\b")
_NOT_A_TOWN = re.compile(
    r"[,/&;()]|\b(?:and|remote|statewide|various|multiple|utah|nationwide)\b", re.IGNORECASE
)


def _date(value: str) -> str | None:
    """'10/30/26', '06/2/25' and '08/31//2022' -> ISO dates."""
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
    """'1,270' and '645 Revised' -> 1270 and 645."""
    match = re.match(r"\s*(\d[\d,]*)", value)
    return int(match.group(1).replace(",", "")) if match else None


def _tables(html: str) -> dict[int, str]:
    """Each year's table, by the year in the heading just before it."""
    tables: dict[int, str] = {}
    headings = list(_HEADING.finditer(html))
    for index, heading in enumerate(headings):
        year = _table.text(heading.group(2))
        if not re.fullmatch(r"\d{4}", year):
            continue
        # Up to the next heading: a year heading with no table of its own has none here.
        end = headings[index + 1].start() if index + 1 < len(headings) else len(html)
        table = _TABLE.search(html, heading.end(), end)
        if table:
            tables.setdefault(int(year), table.group(0))
    return tables


def _rows(table: str) -> list[dict[str, Any]]:
    headings, records = _table.read(table, "company name")
    missing = [name for name in REQUIRED if name not in headings]
    if missing:
        raise ValueError(f"Utah's WARN table lacks column(s): {', '.join(missing)}")
    rows: list[dict[str, Any]] = []
    for cells in records:
        record = dict(zip(headings, cells, strict=False))
        company = record.get("company name", "")
        notice_date = _date(record.get("date of notice", ""))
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
                "employees": _int(record.get("affected workers", "")),
                "address": "" if town else place,
                "industry": None,
                "city": place if town else None,
                "region": None,
                "notice_ref": f"{company} | {notice_date}",
            }
        )
    return rows


def _years() -> list[int]:
    """This year and the HISTORY_YEARS before it, newest first."""
    year = dt.datetime.now(dt.UTC).year
    return list(range(year, year - HISTORY_YEARS - 1, -1))


def parse(html: str, years: list[int] | None = None) -> list[dict[str, Any]]:
    """Rows from the tables of `years` (this year and last by default).

    Records without a company or a readable date are skipped. Raises
    ValueError when the page has none of those years' tables: it is not
    the page expected.
    """
    wanted = years or _years()
    tables = _tables(html)
    found = [year for year in wanted if year in tables]
    if not found:
        raise ValueError(f"No WARN table for {wanted} on Utah's page")
    for year in sorted(set(wanted) - set(found), reverse=True):
        log.info("Utah's page has no WARN table for %d yet", year)
    return [row for year in found for row in _rows(tables[year])]


def load(
    url: str | None = None, file: str | Path | None = None
) -> tuple[list[dict[str, Any]], str]:
    """This year's and last year's rows and where they came from (a saved page, or its URL)."""
    if file:
        return parse(Path(file).read_text(encoding="utf-8")), str(file)
    origin = url or PAGE
    headers = {"User-Agent": fetch.USER_AGENT, "Accept": "text/html"}
    with httpx.Client(headers=headers, timeout=fetch.TIMEOUT, follow_redirects=True) as http:
        res = http.get(origin)
        res.raise_for_status()
    return parse(res.text), origin
