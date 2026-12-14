"""North Dakota: Job Service North Dakota's list of WARN notices.

Job Service North Dakota publishes the notices it has received since 2015
as one PDF, "WARN Notices 2015 to present", on its documents page
(jobsnd.com/documents), under a name that does not change. It is a
spreadsheet printed to PDF, two pages, updated a few times a year. A run
reads it once and keeps the notices dated from 1 January of the year
before. jobsnd.com sits behind Cloudflare and answers warnBot; its
robots.txt disallows nothing here.

Each line is one notice:

    Company Name
    Location                     "Fargo, ND", "Nationwide - Remote", "Statewide"
    WARN Dated                   the notice date
    Date of Layoff/Closure       a date, or "beginning 9/26/2025": the first date is kept
    Number Laid Off/Affected
    Notes                        free text, often running over several lines: not stored

The columns are printed at the same place on every line, so a line whose
third run of text is a date is a notice, read in order; lines without one
are the notes' overflow and are passed over. North Dakota issues no notice
number, so the notice is the company and the date. A location in North
Dakota is stored as the city, anything else as the address. There is no
county, type or industry.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import httpx

from warnbot import fetch
from warnbot.sources import _pdf

STATE = "ND"
PAGE = "https://www.jobsnd.com/documents"
FILE = (
    "https://www.jobsnd.com/sites/www/files/documents/jsnd-documents/"
    "WARN%20Notices%202015%20to%20present.pdf"
)
_DATE = re.compile(r"\d{1,2}/\d{1,2}/\d{2,4}$")


def parse(data: bytes) -> list[dict[str, Any]]:
    """Every notice in the PDF."""
    rows: list[dict[str, Any]] = []
    for lines in _pdf.pages(data):
        for line in lines:
            runs = _pdf.runs(line)
            if len(runs) < 4 or not _DATE.match(runs[2]):
                continue
            company, place, dated = runs[0], runs[1], runs[2]
            notice_date = _pdf.date(dated)
            if not notice_date:
                continue
            in_state = place.endswith(", ND")
            rows.append(
                {
                    "state": STATE,
                    "county": "",
                    "notice_date": notice_date,
                    "processed_date": None,
                    "effective_date": _pdf.date(runs[3]),
                    "company": company,
                    "layoff_closure": "",
                    "employees": _pdf.number(runs[4]) if len(runs) > 4 else None,
                    "address": "" if in_state else place,
                    "industry": None,
                    "city": place.removesuffix(", ND") if in_state else None,
                    "region": None,
                    "notice_ref": f"{company} | {notice_date}",
                }
            )
    if not rows:
        raise ValueError(f"No notices found in {FILE}: has the list changed its layout?")
    return rows


def load(
    url: str | None = None, file: str | Path | None = None
) -> tuple[list[dict[str, Any]], str]:
    """The list's notices and where they came from; a live run keeps the window."""
    if file:
        return parse(Path(file).read_bytes()), str(file)
    origin = url or FILE
    headers = {"User-Agent": fetch.USER_AGENT, "Accept": "application/pdf, */*;q=0.5"}
    res = httpx.get(origin, headers=headers, timeout=fetch.TIMEOUT, follow_redirects=True)
    res.raise_for_status()
    floor = _pdf.since().isoformat()
    return [row for row in parse(res.content) if row["notice_date"] >= floor], origin
