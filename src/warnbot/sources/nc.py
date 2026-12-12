"""North Carolina: the Department of Commerce's WARN summary list.

The Division of Workforce Solutions publishes one "Workforce WARN Summary
List" page a year on commerce.nc.gov, a plain table of every notice filed
that year, and updates it as notices arrive. The page's address is built
from the year. A run reads this year's page and last year's: two requests.
A year with no such page (404) is passed over, as long as one of the two
answers: the page for a new year may not exist in early January, and before
2026 the state published the list only as a PDF report, which is not read.

Each record is one worksite of a notice:

    County                              "Wake County"; "N/A" for a site outside the state
    Warn Number                         the state's own number, such as 202600009
    Date of Notice                      the notice date
    Date Received by NC                 stored as the processed date
    Effective Date
    WARN Notice: WARN Notice Name       the company
    WARN notice type                    "Closure" or "Layoff"
    Type of layoff or closure           "Permanent" or "Temporary"
    Number affected at this location
    Address 1, City

The WARN number is the notice_ref: a notice that covers two sites is two
records with one number, and so one notice. North Carolina reports no
industry or region, and the list holds no contact details.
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

STATE = "NC"
PAGE = "https://www.commerce.nc.gov/document-collection/workforce-warn-reports"
LIST = (
    "https://www.commerce.nc.gov/data-tools-reports/labor-market-data-tools/"
    "workforce-warn-reports/report-workforce-warn-summary-list-{year}"
)
HISTORY_YEARS = 1  # whole years read before the current one
FIRST_YEAR = 2026  # the first year published as a page

# Table heading (lower case) -> what it holds.
COLUMNS = {
    "county": "county",
    "warn number": "ref",
    "date of notice": "notice_date",
    "date received by nc": "processed_date",
    "effective date": "effective_date",
    "warn notice: warn notice name": "company",
    "warn notice type": "kind",
    "type of layoff or closure": "duration",
    "number affected at this location": "employees",
    "address 1": "address",
    "city": "city",
}
REQUIRED = ("warn number", "date of notice", "warn notice: warn notice name")

_DATE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")


def _date(value: str) -> str | None:
    """'1/7/2026' -> '2026-01-07'."""
    match = _DATE.search(value)
    if not match:
        return None
    month, day, year = (int(part) for part in match.groups())
    try:
        return dt.date(year, month, day).isoformat()
    except ValueError:
        return None


def _int(value: str) -> int | None:
    match = re.fullmatch(r"(\d[\d,]*)", value.strip())
    return int(match.group(1).replace(",", "")) if match else None


def parse(html: str) -> list[dict[str, Any]]:
    """Rows from one year's page; records without a number, a company or a date are skipped."""
    headings, records = _table.read(html, "warn number")
    missing = [name for name in REQUIRED if name not in headings]
    if missing:
        raise ValueError(f"North Carolina's WARN table lacks column(s): {', '.join(missing)}")
    unknown = sorted({name for name in headings if name} - set(COLUMNS))
    if unknown:
        log.warning("Unrecognised North Carolina column(s), ignored: %s", ", ".join(unknown))
    rows: list[dict[str, Any]] = []
    for cells in records:
        record = {COLUMNS[n]: c for n, c in zip(headings, cells, strict=False) if n in COLUMNS}
        ref, company = record.get("ref", ""), record.get("company", "")
        notice_date = _date(record.get("notice_date", ""))
        if not ref or not company or not notice_date:
            continue
        county = record.get("county", "")
        rows.append(
            {
                "state": STATE,
                "county": "" if county.upper() == "N/A" else county,
                "notice_date": notice_date,
                "processed_date": _date(record.get("processed_date", "")),
                "effective_date": _date(record.get("effective_date", "")),
                "company": company,
                # 'Closure' and 'Permanent' -> 'Closure Permanent', California's form.
                "layoff_closure": _table.text(
                    f"{record.get('kind', '')} {record.get('duration', '')}"
                ),
                "employees": _int(record.get("employees", "")),
                "address": record.get("address", ""),
                "industry": None,
                "city": record.get("city") or None,
                "region": None,
                "notice_ref": ref,  # the state's own WARN number
            }
        )
    return rows


def _years() -> list[int]:
    year = dt.datetime.now(dt.UTC).year
    return [y for y in range(year, year - HISTORY_YEARS - 1, -1) if y >= FIRST_YEAR]


def load(
    url: str | None = None, file: str | Path | None = None
) -> tuple[list[dict[str, Any]], str]:
    """The list's rows and where they came from (a saved page, or the first page read)."""
    if file:
        return parse(Path(file).read_text(encoding="utf-8")), str(file)
    template = url or LIST
    rows: list[dict[str, Any]] = []
    origins: list[str] = []
    headers = {"User-Agent": fetch.USER_AGENT, "Accept": "text/html"}
    with httpx.Client(headers=headers, timeout=fetch.TIMEOUT, follow_redirects=True) as http:
        for year in _years():
            origin = template.format(year=year)
            res = http.get(origin)
            if res.status_code == 404:
                log.info("North Carolina has no WARN summary list for %d", year)
                continue
            res.raise_for_status()
            rows.extend(parse(res.text))
            origins.append(origin)
    if not origins:
        raise ValueError(f"No WARN summary list found for {_years()} at {template}")
    return rows, origins[0]
