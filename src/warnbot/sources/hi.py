"""Hawaii: the Department of Labor and Industrial Relations' WARN notices.

Since 1 August 2026 the Workforce Development Division lists notices on one
page (PAGE), newest first, each a link to a page of its own:

    Catalight Foundation Reduction in Operations - December 8, 2026

The link is the employer, often followed by what is happening ("Business
Closure", "(Workforce Reduction)"), then the day the department received
the notice. The notice's page has the count ("Number of Affected Employees
(Total)"), read once per notice by `details`. It also names the employer's
contact person, which is never read or kept.

Notices before August 2026 are on the Workforce Development Council's page
for each year (ARCHIVE), one line each, the date first and the employer
linking to the notice itself, a PDF:

    December 15, 2025 - <a href="...pdf">JINYA Hawaii. inc. (dba JINYA ...)</a>

Those are read for the date and the employer only: the PDFs are letters
that carry the names and phone numbers of the employer's contacts, so they
are never read, and those notices have no count. A line can say "Conditional
WARN" or "UPDATE"; one that only says a notice was rescinded ("WARN
Rescinded - May 1, 2026"), naming no employer, is skipped.

Notices received on or after 1 January of the year before are kept: the
current page and the year pages from then to 2026, the last year on the
council's site. Hawaii issues no notice number, so the notice is its own
page (or PDF). The lists give no city, county or industry, and the
employer's address on a notice's page is often a head office elsewhere, so
none is kept.

labor.hawaii.gov answered the owner's machine and answers GitHub's runners.
"""

from __future__ import annotations

import datetime as dt
import html
import logging
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

import httpx

from warnbot import fetch

log = logging.getLogger(__name__)

STATE = "HI"
PAGE = "https://labor.hawaii.gov/wdd/warn-notices/"
ARCHIVE = "https://labor.hawaii.gov/wdc/{year}-warn-notices/"
LAST_ARCHIVE = 2026  # the council's year pages stop when the division's list began
HISTORY_YEARS = 1  # whole years kept before the current one
DELAY = 2  # seconds before each notice page

_MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December"
_DAY = rf"(?:{_MONTHS})\s+\d{{1,2}},\s+\d{{4}}"
_DASH = "\\s*[\u2013\u2014-]\\s*"  # en dash, em dash, hyphen
_RAW_DASH = f"(?:{_DASH}|\\s*(?:&#821[12];|&[nm]dash;)\\s*)"  # as written in the HTML
# The division's list: a link to the notice's page, "Employer [what] - Month D, YYYY".
_CURRENT = re.compile(
    r'<a\s[^>]*href="(?P<href>https://labor\.hawaii\.gov/wdd/warn-notices/[^"]+)"[^>]*>'
    r"(?P<text>.*?)</a>",
    re.S,
)
# A year page: "<p>Month D, YYYY - [label -] <a href=...pdf>Employer</a> [more]</p>".
_ARCHIVED = re.compile(
    rf"<p>\s*(?P<day>{_DAY}){_RAW_DASH}(?P<label>[^<]*?)\s*"
    r'<a\s[^>]*href="(?P<href>[^"]+\.pdf)"[^>]*>(?P<text>.*?)</a>(?P<more>[^<]*)</p>',
    re.S,
)
# What follows the employer in a current link: what is happening to the workers.
_WHAT = re.compile(
    rf"^(?P<company>.+?)(?:{_DASH}|\s+)\(?(?P<what>(?:Reduction in|Business Closure|Restaurant"
    r" Closure|Permanent|Temporary|Workforce Reduction|Asset Sale|Non-Union|Layoffs?|Closure)\b"
    r".*)$"
)
_RESCINDED = re.compile(r"^\s*WARN\s+Rescinded\b", re.I)


def _text(fragment: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", fragment))).strip()


def _date(text: str) -> str | None:
    try:
        return dt.datetime.strptime(re.sub(r"\s+", " ", text), "%B %d, %Y").date().isoformat()
    except ValueError:
        return None


def _split(title: str) -> tuple[str, str]:
    """(employer, what is happening) from a current link's title, the date taken off."""
    match = _WHAT.match(title)
    if not match:
        return title, ""
    what = match["what"].strip()
    if title[match.start("what") - 1] == "(" and what.endswith(")"):
        what = what[:-1]
    return match["company"].strip(" ,-\u2013"), what


def _row(company: str, notice_date: str, what: str, ref: str) -> dict[str, Any]:
    return {
        "state": STATE,
        "county": "",
        "notice_date": notice_date,  # the day the department received it
        "processed_date": None,
        "effective_date": None,
        "company": company,
        "layoff_closure": what,
        "employees": None,  # from the notice's page (details); none for a PDF
        "address": "",
        "industry": None,
        "city": None,
        "region": None,
        "notice_ref": ref,
    }


def _ref(href: str) -> str:
    """The notice's page or PDF, as a path on labor.hawaii.gov."""
    return unquote(urlsplit(href).path)


def parse(page: str) -> list[dict[str, Any]]:
    """Rows from the division's list or a council year page, whichever `page` is."""
    rows: list[dict[str, Any]] = []
    for match in _CURRENT.finditer(page):
        title = _text(match["text"])
        parts = re.split(_DASH + rf"(?=(?:{_MONTHS})\s)", title)
        notice_date = _date(parts[-1]) if len(parts) > 1 else None
        if not notice_date:
            continue
        company, what = _split(" \u2013 ".join(parts[:-1]))
        rows.append(_row(company, notice_date, what, _ref(match["href"])))
    for match in _ARCHIVED.finditer(page):
        company = _text(match["text"])
        more = _text(match["more"])
        if more.startswith("("):
            company = f"{company} {more}"
        notice_date = _date(match["day"])
        if not company or not notice_date:
            continue
        if _RESCINDED.match(company):
            log.info("Hawaii: skipped a rescission naming no employer (%s)", match["href"])
            continue
        what = _text(match["label"]).strip(" -\u2013")
        rows.append(_row(company, notice_date, what, _ref(match["href"])))
    if not rows:  # every page lists notices: this is a bot check, a notice or a moved page
        raise ValueError("Not Hawaii's WARN list: no notices in a form warnBot reads")
    return rows


def _since() -> dt.date:
    """1 January of the year before the current one."""
    return dt.date(dt.datetime.now(dt.UTC).year - HISTORY_YEARS, 1, 1)


def _get(http: httpx.Client, url: str) -> str:
    res = http.get(url)
    res.raise_for_status()
    return res.text


def read(since: dt.date | None, url: str = PAGE) -> list[dict[str, Any]]:
    """Rows received on or after `since` (every year page from 2019 for None)."""
    headers = {"User-Agent": fetch.USER_AGENT, "Accept": "text/html"}
    first = since.year if since else 2019
    with httpx.Client(headers=headers, timeout=fetch.TIMEOUT, follow_redirects=True) as http:
        rows = parse(_get(http, url))
        for year in range(first, LAST_ARCHIVE + 1):
            time.sleep(DELAY)
            rows += parse(_get(http, ARCHIVE.format(year=year)))
    floor = since.isoformat() if since else ""
    return [row for row in rows if row["notice_date"] >= floor]


def load(
    url: str | None = None, file: str | Path | None = None
) -> tuple[list[dict[str, Any]], str]:
    """The notices and where they came from (a saved page, read whole, or the pages' URLs)."""
    if file:
        return parse(Path(file).read_text(encoding="utf-8")), str(file)
    origin = url or PAGE
    return read(_since(), origin), origin


_SECTION = re.compile(
    r"Number of Affected Employees(?P<body>.*?)(?:Company/Employer Information|Summary of)",
    re.S | re.I,
)
_HAWAII = re.compile(r"hawai|statewide|in the state", re.I)
# A line about the workers who lose their jobs, not the size of the workplace.
_AFFECTED = re.compile(r"affected|laid off|terminat|separat|eliminat|lose", re.I)
_SIZE = re.compile(r"\bwork at\b|\bemployed at\b|covered establishment| out of ", re.I)
_NUMBER = re.compile(r"\d[\d,]*")


def parse_details(page: str) -> dict[str, Any]:
    """The count from a notice's page: Hawaii's own where it is given apart from the total.

    The section is written as sentences ("Approximately 46 employees are
    affected statewide"; "Number of employees affected nationwide: 81" then
    "Hawaii-based employees affected: 2"; "Total employees statewide: 212"
    then "Employees affected by partial closing: 3"). A line about workers
    affected, laid off, terminated or separated is taken first, one about
    Hawaii before the others, passing over the workplace's size ("employees
    at the covered establishment", "work at"). Failing that, the section's
    first figure is the count: most pages give one total only ("Total
    employees statewide: 62"), under the department's heading for the
    number affected. Counts by site ("35 out of 428 employees") are never
    read.
    """
    if "WARN Notice" not in page:
        raise ValueError("Not a Hawaii WARN notice's page")
    # From the heading on: the page's description in <head> repeats the headings.
    section = _SECTION.search(page, max(0, page.find("<h1")))
    if not section:
        return {"employees": None}
    lines = [_text(line) for line in re.split(r"<(?:br|/p|/li|/h\d)[^>]*>", section["body"])]
    lines = [line for line in lines if " out of " not in line]
    affected = [line for line in lines if _AFFECTED.search(line) and not _SIZE.search(line)]
    # A line about the workers affected, Hawaii's first; else the section's
    # first figure, which the department gives as the number affected.
    for line in [*sorted(affected, key=lambda line: not _HAWAII.search(line)), *lines]:
        number = _NUMBER.search(line.rsplit(":", 1)[-1] if ":" in line else line)
        if number:
            return {"employees": int(number[0].replace(",", ""))}
    return {"employees": None}


def details(ref: str) -> dict[str, Any]:
    """Fetch notice `ref`'s page and read its count; a PDF notice is not read."""
    if ref.lower().endswith(".pdf"):
        return {}
    time.sleep(DELAY)
    headers = {"User-Agent": fetch.USER_AGENT, "Accept": "text/html"}
    res = httpx.get(
        f"https://labor.hawaii.gov{ref}", headers=headers, timeout=fetch.TIMEOUT,
        follow_redirects=True,
    )  # fmt: skip
    res.raise_for_status()
    return parse_details(res.text)
