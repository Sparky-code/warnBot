"""South Carolina: the Department of Employment and Workforce's WARN reports.

The department publishes one "WARN Report" PDF a year on SC Works
(scworks.org), linked from its "Layoff Notification Reports" page (PAGE).
The current year's file is replaced at each update under a name carrying
its date ("2026 South Carolina WARN_Report 12112026_0.pdf"), so a run reads
the page, takes the first link for this year and for last year, and reads
both: three requests, a second apart. It keeps the notices dated from
1 January of last year. scworks.org has no robots.txt (404) and answers
warnBot.

Each report is a table, one line per notice:

    Company                the company; a long name can wrap onto the next
                           line, which may be another notice's line
    County                 "Spartanburg", "Statewide - Multiple Counties"
    Notice Date
    Layoff/Closure Date    a date or a range: the first date is kept
    Impacted
    Layoff/Closure         "Permanent Layoff", "Permanent Closure"
    Address                the site's, or a head office elsewhere

`_pdf.table` reads the columns by where their headings are printed on each
page. South Carolina issues no notice number, so the notice is the company
and the notice date. A name that wraps onto another notice's line is read
in two halves ("Foster" and "Family Endeavors, Inc."); nothing in the
report tells the halves apart from two companies. The address is stored
as published; there is no city column. A county is stored with " County"
added; "Statewide - Multiple Counties" is left out.
"""

from __future__ import annotations

import datetime as dt
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

import httpx

from warnbot import fetch
from warnbot.sources import _pdf

STATE = "SC"
PAGE = "https://scworks.org/employer/employer-programs/risk-closing/layoff-notification-reports"
DELAY = 1.0

C = _pdf.Column
COLUMNS = (
    C("company", "Company"),
    C("county", "County"),
    C("dated", "Notice Date"),
    C("effective", "Layoff/Closure Date"),
    C("employees", "Impacted"),
    C("type", "Layoff/Closure"),
    C("address", "Address"),
)
_STARTS = re.compile(r"\d{1,2}/\d{1,2}/\d{2,4}$")
_STOP = re.compile(r"Total WARN:|Media Inquiries|For more information")
_LINK = re.compile(r'<a[^>]+href="([^"]+\.pdf)"[^>]*>(.*?)</a>', re.IGNORECASE | re.DOTALL)


def parse(data: bytes) -> list[dict[str, Any]]:
    """Every notice in one year's report."""
    rows: list[dict[str, Any]] = []
    for record in _pdf.table(data, COLUMNS, "dated", _STARTS, _STOP):
        notice_date = _pdf.date(record["dated"])
        company = record["company"]
        if not notice_date or not company:
            continue
        county = record["county"]
        rows.append(
            {
                "state": STATE,
                "county": "" if not county or "statewide" in county.lower() else f"{county} County",
                "notice_date": notice_date,
                "processed_date": None,
                "effective_date": _pdf.date(record["effective"]),
                "company": company,
                "layoff_closure": record["type"],
                "employees": _pdf.number(record["employees"]),
                "address": record["address"],
                "industry": None,
                "city": None,
                "region": None,
                "notice_ref": f"{company} | {notice_date}",
            }
        )
    return rows


def links(html: str, base: str = PAGE) -> dict[int, str]:
    """Year -> the first report linked for it ("2026 Layoff Notifications")."""
    found: dict[int, str] = {}
    for href, _text in _LINK.findall(html):
        name = re.sub(r"%20|\s+", " ", href)
        year = re.search(r"\b(20\d\d) South Carolina WARN", name)
        if year and "WARN" in name and int(year.group(1)) not in found:
            found[int(year.group(1))] = urljoin(base, href)
    return found


def load(
    url: str | None = None, file: str | Path | None = None
) -> tuple[list[dict[str, Any]], str]:
    """The reports' notices and where they came from; a live run keeps the window.

    `url` is one report itself; without it the reports are found on PAGE.
    """
    if file:
        return parse(Path(file).read_bytes()), str(file)
    headers = {"User-Agent": fetch.USER_AGENT, "Accept": "text/html, application/pdf;q=0.9"}
    with httpx.Client(headers=headers, timeout=fetch.TIMEOUT, follow_redirects=True) as http:
        if url:
            reports = [url]
        else:
            page = http.get(PAGE)
            page.raise_for_status()
            year = dt.datetime.now(dt.UTC).year
            found = links(page.text, str(page.url))
            reports = [found[y] for y in (year, year - 1) if y in found]
            if not reports:
                raise ValueError(f"No WARN report for {year} or {year - 1} linked from {PAGE}")
        rows: list[dict[str, Any]] = []
        for report in reports:
            time.sleep(DELAY)
            res = http.get(report)
            res.raise_for_status()
            rows.extend(parse(res.content))
    floor = _pdf.since().isoformat()
    return [row for row in rows if row["notice_date"] >= floor], " and ".join(reports)
