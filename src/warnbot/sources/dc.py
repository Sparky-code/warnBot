"""District of Columbia: the Department of Employment Services' WARN notifications.

The department's Rapid Response team publishes one "Industry Closings and
Layoffs WARN Notifications" page a year on does.dc.gov, a plain table of the
notices filed that year, and adds to it as notices arrive. The page's
address is built from the year. A run reads this year's page and last
year's: two requests, a second apart. A year with no such page (404) is
passed over, as long as one of the two answers: the page for a new year may
not exist in early January.

The pages are written by hand, and each record is one notice:

    Notice Date                    "February 2, 2026"
    Organization Name              the company
    Number toEmployees Affected    as the heading is spelled; "76", "1,270",
                                   "TBD", or "54 (amended)": the number is kept
    Effective Layoff Date          one date, a range ("May 19 - June 2, 2026",
                                   "May 9 through September 30, 2025"), "TBD",
                                   or "Various Dates through June 29, 2025"
    Code Type                      1 = Layoff, 2 = Permanent Closure (the
                                   legend under the table)

A range of effective dates keeps its beginning, which takes the year of the
date after it when it has none of its own. "Various Dates through ..." names
only the last day, so no effective date is stored for it, as for "TBD".

The District issues no notice number, so the notice is the company and the
notice date, as for Ohio and Maryland. An amendment is a record of its own
with "(amended)" beside its number, and the type is then stored as "Layoff
(amended)". One listed under the notice date of the notice it amends stays
in that notice as a further row. One listed under a later date of its own,
as they have been so far, becomes a notice of its own: nothing in the table
says which notice it amends, and the company's name is often typed
differently from one record to the next.

The table gives no address, city, county or industry, and holds no contact
details. A notice date is stored as typed, including the odd one typed with
the wrong year.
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

STATE = "DC"
LIST = "https://does.dc.gov/page/industry-closings-and-layoffs-warn-notifications-{year}"
# The department has no page above the yearly ones; this year's lists the earlier years.
PAGE = LIST.format(year=dt.datetime.now(dt.UTC).year)
HISTORY_YEARS = 1  # whole years read before the current one
DELAY = 1  # seconds between the two requests; robots.txt sets no crawl delay

# A word in the table heading (lower case) -> what the column holds. The
# headings are matched loosely: one is misspelled and may be put right.
COLUMNS = {
    "notice date": "notice_date",
    "organization": "company",
    "employees": "employees",
    "effective": "effective_date",
    "code": "code",
}
REQUIRED = ("notice_date", "company")
TYPES = {"1": "Layoff", "2": "Permanent Closure"}

_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_MONTH = r"([A-Za-z]{3,9})\.?"
_START = re.compile(rf"\s*{_MONTH}\s*(\d{{1,2}})(?!\d)(?:\s*,?\s*(\d{{4}})\b)?")


def _month(name: str) -> int | None:
    key = name[:3].lower()
    return _MONTHS.index(key) + 1 if key in _MONTHS else None


def _date(value: str) -> str | None:
    """The date the text begins with, as an ISO date.

    'June 24,2025' -> '2025-06-24'. A range keeps its beginning, with the
    year of what follows where it has none: 'May 19 - June 2, 2026' ->
    '2026-05-19', and 'December 15 - January 9, 2027' -> '2026-12-15'.
    Text that does not begin with a date ('TBD', 'Various Dates through
    June 29, 2025') has none.
    """
    match = _START.match(value)
    month = _month(match.group(1)) if match else None
    if not match or not month:
        return None
    day = int(match.group(2))
    if match.group(3):
        year = int(match.group(3))
    else:
        rest = value[match.end() :]
        later = re.search(r"\b(\d{4})\b", rest)
        if not later:
            return None
        year = int(later.group(1))
        # The month the range ends in, when one is named before that year.
        names = re.findall(r"[A-Za-z]{3,9}", rest[: later.start()])
        ends = [m for m in (_month(name) for name in names) if m]
        if ends and ends[-1] < month:
            year -= 1  # the range runs over the new year
    try:
        return dt.date(year, month, day).isoformat()
    except ValueError:
        return None


def _int(value: str) -> int | None:
    """'1,270' and '54 (amended)' -> 1270 and 54; 'TBD' -> None."""
    match = re.match(r"\s*(\d[\d,]*)", value)
    return int(match.group(1).replace(",", "")) if match else None


def _type(code: str, employees: str) -> str:
    """'1' -> 'Layoff'; with '54 (amended)' as the number, 'Layoff (amended)'."""
    kind = TYPES.get(code.strip(), code.strip())
    return f"{kind} (amended)".strip() if re.search(r"amend", employees, re.I) else kind


def _columns(headings: list[str]) -> list[str | None]:
    """What each column holds, or None for one not recognised."""
    return [next((v for k, v in COLUMNS.items() if k in name), None) for name in headings]


def parse(html: str) -> list[dict[str, Any]]:
    """Rows from one year's page; records without a company or a notice date are skipped."""
    headings, records = _table.read(html, "notice date")
    columns = _columns(headings)
    missing = [name for name in REQUIRED if name not in columns]
    if missing:
        raise ValueError(f"The District's WARN table lacks column(s): {', '.join(missing)}")
    unknown = sorted(n for n, column in zip(headings, columns, strict=True) if n and not column)
    if unknown:
        log.warning("Unrecognised District column(s), ignored: %s", ", ".join(unknown))
    rows: list[dict[str, Any]] = []
    for cells in records:
        record = {c: cell for c, cell in zip(columns, cells, strict=False) if c}
        company = record.get("company", "")
        notice_date = _date(record.get("notice_date", ""))
        if not company or not notice_date:
            continue
        code = record.get("code", "")
        if code and code not in TYPES:
            log.warning("Unknown District code type %r for %s", code, company)
        rows.append(
            {
                "state": STATE,
                "county": "",
                "notice_date": notice_date,
                "processed_date": None,
                "effective_date": _date(record.get("effective_date", "")),
                "company": company,
                "layoff_closure": _type(code, record.get("employees", "")),
                "employees": _int(record.get("employees", "")),
                "address": "",
                "industry": None,
                "city": None,
                "region": None,
                "notice_ref": f"{company} | {notice_date}",
            }
        )
    return rows


def _years() -> list[int]:
    year = dt.datetime.now(dt.UTC).year
    return list(range(year, year - HISTORY_YEARS - 1, -1))


def load(
    url: str | None = None, file: str | Path | None = None
) -> tuple[list[dict[str, Any]], str]:
    """The notices' rows and where they came from (a saved page, or the first page read)."""
    if file:
        return parse(Path(file).read_text(encoding="utf-8")), str(file)
    template = url or LIST
    rows: list[dict[str, Any]] = []
    origins: list[str] = []
    headers = {"User-Agent": fetch.USER_AGENT, "Accept": "text/html"}
    with httpx.Client(headers=headers, timeout=fetch.TIMEOUT, follow_redirects=True) as http:
        # An address given without a year in it is one page, read once.
        years = _years() if "{year}" in template else _years()[:1]
        for count, year in enumerate(years):
            if count:
                time.sleep(DELAY)
            origin = template.format(year=year)
            res = http.get(origin)
            if res.status_code == 404:
                log.info("The District has no WARN notifications page for %d", year)
                continue
            res.raise_for_status()
            rows.extend(parse(res.text))
            origins.append(origin)
    if not origins:
        raise ValueError(f"No WARN notifications page found for {_years()} at {template}")
    return rows, origins[0]
