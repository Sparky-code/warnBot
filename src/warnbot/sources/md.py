"""Maryland: the Department of Labor's WARN log.

The Division of Workforce Development and Adult Learning lists the notices
it receives in one table on labor.maryland.gov: the current year on
warn.shtml, and each earlier year on a page of its own (warn2025.shtml). A
run reads the current page and last year's: two requests. Last year's page
may be missing (404) and is then passed over.

The site's robots.txt allows these pages to ordinary bots and adds
"Content-Signal: ai-input=no". warnBot only records and republishes the
notices. Should AI ever read the stored notices outside the owner's own
analysis, Maryland's are to be left out.

The pages are written by hand, and each record is one notice:

    Notice Date
    NAICS Code         stored as the industry ("NAICS 493120")
    Company
    Location           the employer's address, which for remote workers is a
                       head office in another state; stored as the address
    Local Area         the workforce area or county, as typed ("Upper Shore",
                       "Howard County", "Statewide"); stored as the region
    Total Employees    "292", or "5 (Remote workers in MD)": the number is kept
    Effective Date     one date or a range; the first date is kept
    Type               "Plant Closure", "Mass Layoff - No Recall", often
                       followed by a note or an update, which is left out
                       except to mark a rescinded notice "(rescinded)"

Maryland issues no notice number, so the notice is the company and the
notice date, as for Ohio. The department edits a record in place when a
notice is updated; leaving the note out of the type keeps such an edit from
becoming a second row, and an edit to a number or a date becomes a further
row of the same notice. The city cannot be told apart from the rest of the
address and there is no county column. The log holds no contact details.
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

STATE = "MD"
PAGE = "https://www.labor.maryland.gov/employment/warn.shtml"
EARLIER = "https://www.labor.maryland.gov/employment/warn{year}.shtml"
DELAY = 1  # seconds between the two requests; robots.txt sets no crawl delay

# Table heading (lower case) -> what it holds.
COLUMNS = {
    "notice date": "notice_date",
    "naics code": "naics",
    "company": "company",
    "location": "address",
    "local area": "region",
    "total employees": "employees",
    "effective date": "effective_date",
    "type": "type",
}
REQUIRED = ("notice date", "company")

_DATE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")
_NOTE = re.compile(r"\s*[(-]?\s*\b(?:update|note)\s*:.*$", re.IGNORECASE | re.DOTALL)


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
    """'292' and '5 (Remote workers in MD)' -> 292 and 5."""
    match = re.match(r"\s*(\d[\d,]*)", value)
    return int(match.group(1).replace(",", "")) if match else None


def _type(value: str) -> str:
    """'Plant Closure Update: Company relocating ...' -> 'Plant Closure'.

    The one thing kept from a note is that the notice was rescinded.
    """
    kind = re.sub(r"\s*-\s*", " - ", _NOTE.sub("", value)).strip(" -")
    return f"{kind} (rescinded)".strip() if re.search(r"rescind", value, re.I) else kind


def parse(html: str) -> list[dict[str, Any]]:
    """Rows from one page; records without a company or a notice date are skipped."""
    headings, records = _table.read(html, "company")
    missing = [name for name in REQUIRED if name not in headings]
    if missing:
        raise ValueError(f"Maryland's WARN table lacks column(s): {', '.join(missing)}")
    unknown = sorted({name for name in headings if name} - set(COLUMNS))
    if unknown:
        log.warning("Unrecognised Maryland column(s), ignored: %s", ", ".join(unknown))
    rows: list[dict[str, Any]] = []
    for cells in records:
        record = {COLUMNS[n]: c for n, c in zip(headings, cells, strict=False) if n in COLUMNS}
        company = record.get("company", "")
        notice_date = _date(record.get("notice_date", ""))
        if not company or not notice_date:
            continue
        naics = re.sub(r"\D", "", record.get("naics", ""))
        rows.append(
            {
                "state": STATE,
                "county": "",
                "notice_date": notice_date,
                "processed_date": None,
                "effective_date": _date(record.get("effective_date", "")),
                "company": company,
                "layoff_closure": _type(record.get("type", "")),
                "employees": _int(record.get("employees", "")),
                "address": record.get("address", ""),
                "industry": f"NAICS {naics}" if naics else None,
                "city": None,
                "region": record.get("region") or None,
                "notice_ref": f"{company} | {notice_date}",
            }
        )
    return rows


def load(
    url: str | None = None, file: str | Path | None = None
) -> tuple[list[dict[str, Any]], str]:
    """The log's rows and where they came from (a saved page, or the current page's URL)."""
    if file:
        return parse(Path(file).read_text(encoding="utf-8")), str(file)
    origin = url or PAGE
    headers = {"User-Agent": fetch.USER_AGENT, "Accept": "text/html"}
    with httpx.Client(headers=headers, timeout=fetch.TIMEOUT, follow_redirects=True) as http:
        res = http.get(origin)
        res.raise_for_status()
        rows = parse(res.text)
        if not url:
            time.sleep(DELAY)
            year = dt.datetime.now(dt.UTC).year - 1
            res = http.get(EARLIER.format(year=year))
            if res.status_code == 404:
                log.info("Maryland has no WARN page for %d", year)
            else:
                res.raise_for_status()
                rows.extend(parse(res.text))
    return rows, origin
