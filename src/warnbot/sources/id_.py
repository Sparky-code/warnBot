"""Idaho: the Department of Labor's list of WARN notices.

The Idaho Department of Labor publishes the notices it has received since
2009 as one PDF, linked from its "Layoff assistance" page (PAGE). The PDF
is uploaded afresh with each update under a new folder and name
(/wp-content/uploads/2026/12/Idaho-WARN-Notices.pdf), so a run reads the
page, takes the link, and reads the PDF: two requests. It keeps the
notices dated from 1 January of the year before. (The module is `id_`
because `id` is a Python built-in.) labor.idaho.gov answers warnBot; its
robots.txt disallows nothing here.

The PDF is a spreadsheet printed wide, newest first. Each line is one
notice at one site:

    Date of Letter               the notice date
    Updates                      "received 7/2/2026", "revised 7/8/2026": not stored
    Company, Address, City, State, Zip
    No. of Employees Affected    "49", "120 (31 in ID)": the leading number
    Effective or Commencing Date

A line whose first run of text is a date is a notice. Its runs are read
from the right, where the columns are always filled (zip, state and the
count can be missing; each is recognised by its form), so a long company
name that wraps onto a second line keeps only its first line. Idaho issues
no notice number, so the notice is the company and the date. The city is
stored as the city when the state is Idaho; a head office elsewhere goes to
the address. There is no county, type or industry.
"""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx

from warnbot import fetch
from warnbot.sources import _pdf

STATE = "ID"
PAGE = "https://www.labor.idaho.gov/businesses/layoff-assistance/"
DELAY = 1.0

_DATE = re.compile(r"\d{1,2}/\d{1,2}/\d{2,4}$")
_UPDATE = re.compile(r"^(?:received|revised|updated)\b", re.IGNORECASE)
_LINK = re.compile(r'href="([^"]*WARN[^"]*\.pdf)"', re.IGNORECASE)


def _record(runs: list[str]) -> dict[str, str] | None:
    """The fields of one notice's line, or None for a line that is not one."""
    if len(runs) < 4 or not _DATE.match(runs[0]):
        return None
    rest = runs[1:]
    if rest and _UPDATE.match(rest[0]):
        rest = rest[1:]
    fields: dict[str, str] = {"dated": runs[0]}
    if rest and _DATE.match(rest[-1]):
        fields["effective"] = rest.pop()
    if rest and re.match(r"^\(?\d", rest[-1]):
        fields["employees"] = rest.pop()
    if rest and re.fullmatch(r"\d{5}(?:-\d{4})?", rest[-1]):
        fields["zip"] = rest.pop()
    if rest and re.fullmatch(r"[A-Z]{2}", rest[-1]):
        fields["state"] = rest.pop()
    if len(rest) >= 3:
        fields["city"] = rest.pop()
    if len(rest) >= 2:
        fields["address"] = rest.pop()
    fields["company"] = " ".join(rest)
    return fields


def parse(data: bytes) -> list[dict[str, Any]]:
    """Every notice in the PDF."""
    rows: list[dict[str, Any]] = []
    for lines in _pdf.pages(data):
        for line in lines:
            record = _record(_pdf.runs(line))
            notice_date = _pdf.date(record["dated"]) if record else None
            if not record or not notice_date or not record["company"]:
                continue
            in_state = record.get("state", "ID") == "ID"
            city = record.get("city", "")
            where = ", ".join(
                part
                for part in (
                    record.get("address", ""),
                    "" if in_state else city,
                    "" if in_state else record.get("state", ""),
                )
                if part
            )
            rows.append(
                {
                    "state": STATE,
                    "county": "",
                    "notice_date": notice_date,
                    "processed_date": None,
                    "effective_date": _pdf.date(record.get("effective", "")),
                    "company": record["company"],
                    "layoff_closure": "",
                    "employees": _pdf.number(record.get("employees", "")),
                    "address": where,
                    "industry": None,
                    "city": city if in_state and city else None,
                    "region": None,
                    "notice_ref": f"{record['company']} | {notice_date}",
                }
            )
    if not rows:
        raise ValueError("No notices found in Idaho's WARN PDF: has its layout changed?")
    return rows


def link(html: str, base: str = PAGE) -> str:
    """The address of the WARN PDF linked from the page, on the page's own host."""
    for href in _LINK.findall(html):
        url = urljoin(base, str(href))
        if urlsplit(url).netloc.removeprefix("www.") == urlsplit(base).netloc.removeprefix("www."):
            return url
    raise ValueError(f"No WARN PDF linked from {base}")


def load(
    url: str | None = None, file: str | Path | None = None
) -> tuple[list[dict[str, Any]], str]:
    """The list's notices and where they came from; a live run keeps the window.

    `url` is the PDF itself; without it the PDF is found on PAGE.
    """
    if file:
        return parse(Path(file).read_bytes()), str(file)
    headers = {"User-Agent": fetch.USER_AGENT, "Accept": "text/html, application/pdf;q=0.9"}
    with httpx.Client(headers=headers, timeout=fetch.TIMEOUT, follow_redirects=True) as http:
        if url:
            origin = url
        else:
            page = http.get(PAGE)
            page.raise_for_status()
            origin = link(page.text, str(page.url))
            time.sleep(DELAY)
        res = http.get(origin)
        res.raise_for_status()
    floor = _pdf.since().isoformat()
    return [row for row in parse(res.content) if row["notice_date"] >= floor], origin
