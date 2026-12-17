"""Mississippi: the Department of Employment Security's WARN reports.

MDES publishes one PDF a quarter of the program year (July to June) on its
"WARN Information" page (PAGE), each linked under the months it covers
("July-September 2026"). The files live under numbered media addresses
that change with each upload, and a quarter is at times linked more than
once, so a run reads the page, takes the first link for each quarter
ending in last year or this one, and reads those: one request for the page
and one a file, a second apart (eight requests in all late in a year).
mdes.ms.gov sits behind Cloudflare; it refused requests from outside the
United States and answers GitHub's runners. Its robots.txt answers 404.
Since 2026-12-15 MDES has had its whole site offline after a cyberattack,
answering every address with an "MDES Services are Offline" notice; a run
that gets that notice fails saying so, rather than that no report is linked.

Each report is a table, one notice to a record, its cells wrapping over
several lines:

    Date of Notice              the notice date
    Company Name, City, County, Workforce Area
    Event Number                the state's Rapid Response number, "RR-MS-2026-0004",
                                or "N/A" for a notice under the WARN threshold
    NAICS Code & Description    "321113 - Sawmills"
    Type of Action              "Closure", "Layoff"
    Number Affected, Date of Action
    Reason - Comments           begins "WARN" or "NON-WARN"

The reports list notices below the WARN threshold too, marked NON-WARN;
they are recorded with that in their type, as Oregon's small layoffs are.
The event number is the notice_ref where there is one; otherwise the
company and the notice date. A quarter's summary box is not read.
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

STATE = "MS"
PAGE = "https://mdes.ms.gov/information-center/warn-information/"
DELAY = 1.0

C = _pdf.Column
COLUMNS = (
    C("dated", "Date of"),
    C("company", "Company"),
    C("city", "City"),
    C("county", "County"),
    C("area", "Workforce"),
    C("event", "Event"),
    C("naics", "NAICS"),
    C("type", "Type of"),
    C("employees", "Number"),
    C("effective", "Date of"),
    C("reason", "Reason"),
)
_STARTS = re.compile(r"\d{1,2}/\d{1,2}/\d{2,4}$")
# The summary box under the table: its title ("JULY - SEPTEMBER 2026", an en dash
# in the report) and headings.
_STOP = re.compile("^\\s*[A-Z]+\\s*[\u2013-]\\s*[A-Z]+\\s+\\d{4}\\s*$|Types of Notices")
_LINK = re.compile(r'<a[^>]+href="([^"]+\.pdf)"[^>]*>(.*?)</a>', re.IGNORECASE | re.DOTALL)
# The notice MDES puts up in place of every page while its site is offline.
_OFFLINE = re.compile(r"Services\s+are\s+Offline", re.IGNORECASE)
_NOT_A_TOWN = re.compile(r"\b(?:and|remote|statewide)\b|[,/&]", re.IGNORECASE)


def parse(data: bytes) -> list[dict[str, Any]]:
    """Every notice in one quarter's report."""
    rows: list[dict[str, Any]] = []
    for record in _pdf.table(data, COLUMNS, "dated", _STARTS, _STOP):
        notice_date = _pdf.date(record["dated"])
        company = record["company"]
        if not notice_date or not company:
            continue
        number = re.search(r"RR-MS-\d{4}-\d{4}", re.sub(r"\s+", "", record["event"]))
        event = number.group() if number else ""
        warn = not record["reason"].upper().startswith("NON")
        kind = record["type"] if warn else f"{record['type']} (non-WARN)".strip()
        city = record["city"]
        town = bool(city) and not _NOT_A_TOWN.search(city)
        county = record["county"]
        naics = re.match(r"\s*(\d{6})", record["naics"])
        rows.append(
            {
                "state": STATE,
                "county": f"{county} County" if county and not _NOT_A_TOWN.search(county) else "",
                "notice_date": notice_date,
                "processed_date": None,
                "effective_date": _pdf.date(record["effective"]),
                "company": company,
                "layoff_closure": kind,
                "employees": _pdf.number(record["employees"]),
                "address": "" if town else city,
                "industry": f"NAICS {naics.group(1)}" if naics else None,
                "city": city if town else None,
                "region": record["area"] or None,
                "notice_ref": event or f"{company} | {notice_date}",
            }
        )
    return rows


def links(html: str, base: str = PAGE) -> list[tuple[int, str]]:
    """(the year a quarter ends, its report) for each quarter, newest first as linked."""
    found: dict[str, tuple[int, str]] = {}
    for href, text in _LINK.findall(html):
        label = re.sub(r"<[^>]+>|\s+", " ", text).strip()
        year = re.search(r"(20\d\d)\s*$", label)
        if year and label not in found:
            found[label] = (int(year.group(1)), urljoin(base, href))
    return list(found.values())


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
            if _OFFLINE.search(page.text):
                raise ValueError(
                    f"MDES site offline: {PAGE} shows the 'MDES Services are Offline' notice"
                    " in place of the WARN page"
                )
            floor_year = dt.datetime.now(dt.UTC).year - 1
            reports = [link for year, link in links(page.text, str(page.url)) if year >= floor_year]
            if not reports:
                raise ValueError(f"No WARN report since {floor_year} linked from {PAGE}")
        rows: list[dict[str, Any]] = []
        for report in reports:
            time.sleep(DELAY)
            res = http.get(report)
            res.raise_for_status()
            rows.extend(parse(res.content))
    floor = _pdf.since().isoformat()
    kept = {
        row["notice_ref"] + row["notice_date"]: row for row in rows if row["notice_date"] >= floor
    }
    return list(kept.values()), " and ".join(reports)
