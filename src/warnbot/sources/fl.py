"""Florida: FloridaCommerce's WARN notice list (the Rapid Response System).

FloridaCommerce's WARN page on floridajobs.org answers automated requests
with a browser challenge (403), but the list it links to is a separate
application of the agency's, reactwarn.floridajobs.org, which answers
plainly. It serves one HTML table per year, 100 notices to a page, newest
first. This source reads the current year and the one before it (a notice
received in late December can be listed after the year has turned), a
handful of pages in all, pausing between requests.

Florida reports the worksite's address and the industry, and a layoff period
(first and last day) of which only the first day is kept. It reports no
county, no layoff type and no date of its own for the notice: the only date
is the day the state was notified, stored as the notice date.
"""

from __future__ import annotations

import datetime as dt
import logging
import re
import time
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urljoin, urlsplit

import httpx

from warnbot import fetch

log = logging.getLogger(__name__)

STATE = "FL"
PAGE = "https://floridajobs.org/workforce-resources/worker-adjustment-and-retraining-notification-(warn)"
LIST = "https://reactwarn.floridajobs.org/WarnList/Records"
TABLE_ID = "DataTable"
PAUSE = 2.0  # seconds between requests
MAX_PAGES = 30  # per year; a busy year has had three or four

# Column heading -> what it holds. The attachment is a button for the filed letter.
COLUMNS = {
    "Company Name": "company",
    "State Notification Date": "notice_date",
    "Layoff Date": "effective_date",
    "Employees Affected": "employees",
    "Industry": "industry",
    "Attachment": None,
}
REQUIRED = ("Company Name", "State Notification Date")

_PLACE = re.compile(r"^(?P<city>.*?),\s*FL,?\s*(?P<zip>\d{5}(?:-\d{4})?)?$", re.IGNORECASE)


def _text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value)).strip() if value is not None else ""


def _date(value: Any) -> str | None:
    """The first date in the cell: '01-25-27 thru 07-31-27' -> '2027-01-25'."""
    match = re.search(r"\b(\d{1,2})-(\d{1,2})-(\d{2}|\d{4})\b", str(value or ""))
    if not match:
        return None
    month, day, year = (int(g) for g in match.groups())
    try:
        return dt.date(year + 2000 if year < 100 else year, month, day).isoformat()
    except ValueError:
        return None


def _int(value: Any) -> int | None:
    try:
        return int(float(str(value).replace(",", "")))
    except TypeError, ValueError:
        return None


class _Table(HTMLParser):
    """The notice table of one page: headings, body cells as lines, and paging links.

    The first cell of a row holds the company in bold, then the address on
    lines the page separates with "</br>".
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.found = False
        self.headings: list[str] = []
        self.records: list[list[list[str]]] = []  # row -> cell -> lines
        self.bold: list[str] = []  # per row: the bold text of its first cell
        self.links: list[str] = []
        self._depth = 0  # > 0 inside the table
        self._section = ""
        self._cell: list[str] | None = None
        self._in_bold = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "table":
            if self._depth or dict(attrs).get("id") == TABLE_ID:
                self._depth += 1
                self.found = True
            return
        if not self._depth:
            return
        if tag in ("thead", "tbody", "tfoot"):
            self._section = tag
        elif tag == "tr" and self._section == "tbody":
            self.records.append([])
            self.bold.append("")
        elif tag in ("td", "th"):
            self._cell = [""]
        elif tag == "br" and self._cell is not None:
            self._cell.append("")
        elif tag == "b":
            self._in_bold = True
        elif tag == "a" and self._section == "tfoot":
            self.links.append(dict(attrs).get("href") or "")

    def handle_endtag(self, tag: str) -> None:
        if not self._depth:
            return
        if tag == "table":
            self._depth -= 1
        elif tag == "br" and self._cell is not None:  # the page writes "</br>"
            self._cell.append("")
        elif tag == "b":
            self._in_bold = False
        elif tag in ("td", "th") and self._cell is not None:
            lines = [_text(line) for line in self._cell]
            if self._section == "thead":
                self.headings.append(" ".join(filter(None, lines)))
            elif self._section == "tbody" and self.records:
                self.records[-1].append(lines)
            self._cell = None
        elif tag in ("thead", "tbody", "tfoot"):
            self._section = ""

    def handle_data(self, data: str) -> None:
        if self._cell is None:
            return
        self._cell[-1] += data
        if self._in_bold and self._section == "tbody" and self.records and not self.records[-1]:
            self.bold[-1] += data


def _read(html: str) -> _Table:
    table = _Table()
    table.feed(html)
    table.close()
    return table


def _site(lines: list[str], bold: str) -> tuple[str, str, str | None]:
    """(company, address, city) from the first cell's lines."""
    lines = [line.rstrip(" ,") for line in lines if line.strip(" ,")]
    company = _text(bold).rstrip(" ,")
    if company and lines and lines[0] == company:
        lines = lines[1:]
    elif not company and lines:  # no bold name: the first line is all there is to go on
        company, lines = lines[0], lines[1:]
    city = None
    if lines:
        place = _PLACE.match(lines[-1])
        if place:
            city = place["city"].strip(" ,") or None
            lines[-1] = " ".join(filter(None, [f"{city}, FL" if city else "FL", place["zip"]]))
    return company, ", ".join(lines), city


def parse(html: str) -> list[dict[str, Any]]:
    """Rows from one page of the list; records without a company or a date are skipped."""
    table = _read(html)
    if not table.found:
        if "Record(s) found" in html:  # how the list says a year has no notices
            return []
        raise ValueError(f"No notice table ({TABLE_ID}) in the page from {LIST}")
    missing = [name for name in REQUIRED if name not in table.headings]
    if missing:
        raise ValueError(f"The notice table from {LIST} lacks column(s): {', '.join(missing)}")
    unknown = sorted(set(table.headings) - set(COLUMNS))
    if unknown:
        log.warning("Unrecognised Florida list column(s), ignored: %s", ", ".join(unknown))
    rows: list[dict[str, Any]] = []
    for cells, bold in zip(table.records, table.bold, strict=True):
        record = dict(zip(table.headings, cells, strict=False))
        company, address, city = _site(record.get("Company Name", []), bold)
        notice_date = _date(" ".join(record.get("State Notification Date", [])))
        if not company or not notice_date:
            continue
        rows.append(
            {
                "state": STATE,
                "county": "",
                "notice_date": notice_date,
                "processed_date": None,
                "effective_date": _date(" ".join(record.get("Layoff Date", []))),
                "company": company,
                "layoff_closure": "",
                "employees": _int(" ".join(record.get("Employees Affected", []))),
                "address": address,
                "industry": " ".join(filter(None, record.get("Industry", []))) or None,
                "city": city,
                "region": None,
                # One filing lists a row per worksite: the filing is the
                # company and the date the state was notified.
                "notice_ref": f"{company} | {notice_date}",
            }
        )
    return rows


def pages(html: str) -> int:
    """How many pages the list has, from the paging links under the table."""
    numbers = [1]
    for href in _read(html).links:
        for value in parse_qs(urlsplit(href).query).get("page", []):
            if value.isdigit():
                numbers.append(int(value))
    return max(numbers)


def found(html: str) -> int | None:
    """The number of notices the page says the whole list has ('226 Record(s) found')."""
    match = re.search(r"([\d,]+)\s*(?:<[^>]*>\s*)*Record\(s\) found", html)
    return _int(match.group(1)) if match else None


def _get(client: httpx.Client, url: str, params: dict[str, Any] | None = None) -> str:
    res = client.get(
        url, params=params, headers={"User-Agent": fetch.USER_AGENT}, timeout=fetch.TIMEOUT
    )
    res.raise_for_status()
    return res.text


def _listing(client: httpx.Client, url: str) -> list[dict[str, Any]]:
    """Every page of one year's list, starting from its first page."""
    first = _get(client, url)
    rows = parse(first)
    count = pages(first)
    expected = found(first)
    seen = len(_read(first).records)
    if count > MAX_PAGES:
        raise ValueError(f"{url} has {count} pages, more than the {MAX_PAGES} read in one run")
    for number in range(2, count + 1):
        time.sleep(PAUSE)
        html = _get(client, urljoin(url, urlsplit(url).path), _query(url, number))
        rows += parse(html)
        seen += len(_read(html).records)
    if expected is not None and seen != expected:
        raise ValueError(f"{url} says it has {expected} notices, but its pages held {seen}")
    return rows


def _query(url: str, page: int) -> dict[str, Any]:
    query = {k: v[-1] for k, v in parse_qs(urlsplit(url).query).items()}
    return {**query, "page": page}


def load(
    url: str | None = None, file: str | Path | None = None
) -> tuple[list[dict[str, Any]], str]:
    """The list's rows and where they came from.

    A file is one saved page of the list. A URL is one year's list
    (".../WarnList/Records?year=2026"), read through all its pages. With
    neither, last year's and this year's lists are read.
    """
    if file:
        return parse(Path(file).read_text(encoding="utf-8")), str(file)
    with httpx.Client(follow_redirects=True) as client:
        if url:
            return _listing(client, url), url
        year = dt.date.today().year
        rows = _listing(client, f"{LIST}?year={year - 1}")
        time.sleep(PAUSE)
        rows += _listing(client, f"{LIST}?year={year}")
    return rows, LIST
