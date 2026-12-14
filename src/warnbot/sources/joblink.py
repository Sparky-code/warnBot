"""The JobLink job sites several states list their WARN notices in.

Arizona, Kansas, Maine, Vermont and Delaware run the same job-bank product
(America's JobLink Alliance's JobLink), and each has a "WARN Search" at
`/search/warn_lookups`. The search is a form, and its answer is a table of
25 notices to a page with no file or export behind it. A run sends the
form's own search with one filter, the notice date from 1 January of the
year before, sorted oldest first the way the table's heading link sorts
it, and follows each page's "Next" link, two seconds apart. Sorted oldest
first, a notice filed during a run lands on the last page. `read(site,
since=None)` reads the whole list. The hosts' robots.txt keep bots out of
/search/jobs and /search/resumes only.

Each record is one notice at one of an employer's sites:

    Employer       the company; its link leads to the record, /search/warn_lookups/843
    City, ZIP      of the address the employer gave, which for a company
                   based elsewhere is an office in another state
    LWIB Area      the local workforce area handling the notice, such as
                   "5 - ARIZONA@WORK - City of Phoenix"
    Notice Date    "Jan 14, 2025"
    WARN Type      "WARN" on every record the search returns

The number in a record's link is the system's own ID for it and is the
notice_ref. A filing that covers three sites is three records with three
IDs, and so three notices. A record the agency corrects keeps its ID, so a
changed date or name becomes a further row of the same notice.

The table has no number of workers, no layoff date and nothing that tells a
closure from a layoff. The number of workers is on each record's own page
(/search/warn_lookups/843, with the company, the street address and the
notice date); `details` reads it, and the pipeline asks for it once per
notice, when the notice is first seen. The layoff date and the type are on
no page and stay empty. The city and
ZIP are stored together as the address; the city is stored as the city only
when the ZIP is the state's own, since a company based elsewhere gives its
head office. The workforce area, less its number and any program name, is
stored as the region, and as the county too where a state's settings name
one for it. The table holds no contact details.
"""

from __future__ import annotations

import datetime as dt
import logging
import re
import time
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

import httpx

from warnbot import fetch

log = logging.getLogger(__name__)

HISTORY_YEARS = 1  # whole years read before the current one
DELAY = 2  # seconds between pages; robots.txt sets no crawl delay
MAX_PAGES = 100  # 2,500 records, far above the list's size; reaching it means the paging went wrong

# The form's own search: WARN notices only, oldest first. A run adds the start
# of the notice date ("q[notice_on_gteq]").
QUERY = {"q[notice_eq]": "true", "q[s]": "notice_on asc", "commit": "Search"}
SINCE = "q[notice_on_gteq]"

# Table heading (lower case) -> what it holds.
COLUMNS = {
    "employer": "company",
    "city": "city",
    "zip": "zip",
    "lwib area": "area",
    "notice date": "notice_date",
    "warn type": "type",
}
REQUIRED = ("employer", "notice date")


@dataclass(frozen=True)
class Site:
    """One state's JobLink site."""

    state: str  # USPS code
    name: str  # "Arizona", for messages
    root: str  # "https://www.azjobconnection.gov"
    zips: tuple[str, ...]  # the starts of the state's own ZIP codes
    # Workforce areas that lie in one county (lower case) -> the county.
    counties: dict[str, str] = field(default_factory=dict)

    @property
    def page(self) -> str:
        """The search form, the public page for the list."""
        return f"{self.root}/search/warn_lookups/new"

    @property
    def list(self) -> str:
        """Where the search is sent and the list is read."""
        return f"{self.root}/search/warn_lookups"


_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_DATE = re.compile(r"\b([A-Za-z]{3})[a-z]*\.? (\d{1,2}), (\d{4})\b")
_RECORD = re.compile(r"/search/warn_lookups/(\d+)$")
# "5 - ARIZONA@WORK - City of Phoenix", "00 - Vermont Workforce Investment Area"
_AREA = re.compile(r"^(?:\d+\s*-\s*)?(?:[A-Z]+@WORK\s*-\s*)?", re.IGNORECASE)
_NO_MATCHES = "no matches for your search"


def _text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value)).strip() if value is not None else ""


def _date(value: str) -> str | None:
    """'Jan 14, 2025' -> '2025-01-14'."""
    match = _DATE.search(value)
    if not match or match.group(1).lower() not in _MONTHS:
        return None
    month = _MONTHS.index(match.group(1).lower()) + 1
    try:
        return dt.date(int(match.group(3)), month, int(match.group(2))).isoformat()
    except ValueError:
        return None


def _area(value: str) -> str:
    """'5 - ARIZONA@WORK - City of Phoenix' -> 'City of Phoenix'."""
    return _AREA.sub("", value).strip()


class _Page(HTMLParser):
    """Collects the notice table's headings and records and the "Next" link.

    A record is its cells and the ID in its first link to a record's page.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.headings: list[str] = []
        self.records: list[tuple[str, list[str]]] = []
        self.next: str | None = None
        self.text: list[str] = []  # the page's words outside the table
        self._depth = 0
        self._cells: list[str] | None = None
        self._ref = ""
        self._heading = False
        self._buffer: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        at = dict(attrs)
        if tag == "a" and "next_page" in (at.get("class") or "").split() and at.get("href"):
            self.next = at["href"]
        if tag == "table":
            self._depth += 1
        elif self._depth != 1:
            return
        elif tag == "tr":
            self._cells, self._ref, self._heading = [], "", False
        elif tag in ("td", "th") and self._cells is not None:
            self._buffer = []
            self._heading = self._heading or tag == "th"
        elif tag == "a" and self._buffer is not None and not self._ref:
            match = _RECORD.search(at.get("href") or "")
            self._ref = match.group(1) if match else ""

    def handle_endtag(self, tag: str) -> None:
        if tag == "table" and self._depth:
            self._depth -= 1
        elif self._depth != 1:
            return
        elif tag in ("td", "th") and self._buffer is not None:
            if self._cells is not None:
                self._cells.append(_text("".join(self._buffer)))
            self._buffer = None
        elif tag == "tr" and self._cells is not None:
            if self._heading:
                # A sorted column's heading carries an arrow: 'Notice Date ▲'.
                names = [cell.lower().strip(" ▲▼") for cell in self._cells]
                if not self.headings and "employer" in names:
                    self.headings = names
            elif self.headings and self._cells:
                self.records.append((self._ref, self._cells))
            self._cells = None

    def handle_data(self, data: str) -> None:
        if self._depth == 1 and self._buffer is not None:
            self._buffer.append(data)
        elif not self._depth:
            self.text.append(data)


def _read(site: Site, html: str) -> _Page:
    page = _Page()
    page.feed(html)
    page.close()
    if not page.headings and _NO_MATCHES not in _text(" ".join(page.text)).lower():
        raise ValueError(f"No notice table in the page from {site.list}")
    return page


def _rows(site: Site, page: _Page) -> list[dict[str, Any]]:
    if not page.headings:
        return []  # the search found nothing
    names = page.headings
    missing = [name for name in REQUIRED if name not in names]
    if missing:
        raise ValueError(f"The notice table from {site.list} lacks column(s): {', '.join(missing)}")
    unknown = sorted({name for name in names if name} - set(COLUMNS))
    if unknown:
        log.warning("Unrecognised %s table column(s), ignored: %s", site.name, ", ".join(unknown))
    rows: list[dict[str, Any]] = []
    for ref, cells in page.records:
        record = {COLUMNS[n]: c for n, c in zip(names, cells, strict=False) if n in COLUMNS}
        company = record.get("company", "")
        notice_date = _date(record.get("notice_date", ""))
        if not company or not notice_date or record.get("type", "WARN").upper() != "WARN":
            continue
        city, zipcode = record.get("city", ""), record.get("zip", "")
        area = _area(record.get("area", ""))
        rows.append(
            {
                "state": site.state,
                "county": site.counties.get(area.lower(), ""),
                "notice_date": notice_date,
                "processed_date": None,
                "effective_date": None,
                "company": company,
                "layoff_closure": "",
                "employees": None,
                "address": _text(f"{city} {zipcode}"),
                "industry": None,
                # An address outside the state is the company's, not the layoff's.
                "city": city if city and zipcode.startswith(site.zips) else None,
                "region": area or None,
                # The system's own ID for the record; one per site of a filing.
                "notice_ref": ref or f"{company} | {notice_date}",
            }
        )
    return rows


def parse(site: Site, html: str) -> list[dict[str, Any]]:
    """Rows from one page of the table; records without a company or a notice date are skipped."""
    return _rows(site, _read(site, html))


def _since() -> dt.date:
    """1 January of the year before the current one."""
    return dt.date(dt.datetime.now(dt.UTC).year - HISTORY_YEARS, 1, 1)


def read(
    site: Site, since: dt.date | None, url: str | None = None
) -> tuple[list[dict[str, Any]], int]:
    """Rows with a notice date on or after `since` (every row for None), and the pages read.

    The pages are read by their "Next" links until a page has none.
    """
    url = url or site.list
    params = {**QUERY, **({SINCE: since.isoformat()} if since else {})}
    floor = since.isoformat() if since else ""
    found: dict[str, dict[str, Any]] = {}
    headers = {"User-Agent": fetch.USER_AGENT, "Accept": "text/html"}
    with httpx.Client(headers=headers, timeout=fetch.TIMEOUT, follow_redirects=True) as http:
        res = http.get(url, params=params)
        for count in range(1, MAX_PAGES + 1):
            res.raise_for_status()
            page = _read(site, res.text)
            for row in _rows(site, page):
                if row["notice_date"] < floor:
                    raise ValueError(
                        f"{url} gave a notice of {row['notice_date']}, before {floor}:"
                        " the search no longer filters by notice date"
                    )
                found.setdefault(row["notice_ref"], row)
            if not page.next:
                return list(found.values()), count
            time.sleep(DELAY)
            res = http.get(urljoin(str(res.url), page.next))
    raise ValueError(f"{url} has more than {MAX_PAGES} pages: the paging went wrong")


def load(
    site: Site, url: str | None = None, file: str | Path | None = None
) -> tuple[list[dict[str, Any]], str]:
    """The table's rows and where they came from (one saved page, or the search's URL)."""
    if file:
        return parse(site, Path(file).read_text(encoding="utf-8")), str(file)
    origin = url or site.list
    rows, pages = read(site, _since(), origin)
    log.info("Read %d page(s) of the %s WARN search", pages, site.name)
    return rows, origin


class _Details(HTMLParser):
    """A record's page: its "definition list" of headings and values."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.fields: dict[str, str] = {}
        self._heading: list[str] | None = None
        self._value: list[str] | None = None
        self._name = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        kind = dict(attrs).get("class") or ""
        if tag == "h3" and "definition-list__title" in kind:
            self._heading = []
        elif tag == "p" and "definition-list__definition" in kind:
            self._value = []
        elif tag == "br" and self._value is not None:
            self._value.append(", ")

    def handle_endtag(self, tag: str) -> None:
        if tag == "h3" and self._heading is not None:
            self._name = _text("".join(self._heading)).lower()
            self._heading = None
        elif tag == "p" and self._value is not None:
            self.fields[self._name] = _text("".join(self._value)).strip(" ,")
            self._value = None

    def handle_data(self, data: str) -> None:
        if self._heading is not None:
            self._heading.append(data)
        elif self._value is not None:
            self._value.append(data)


def parse_details(html: str) -> dict[str, Any]:
    """The fields a record's page adds to its row: the number of workers."""
    page = _Details()
    page.feed(html)
    page.close()
    if "company name" not in page.fields:
        raise ValueError("Not a WARN record's page: no company name")
    count = re.match(r"\s*(\d[\d,]*)", page.fields.get("number of employees affected", ""))
    return {"employees": int(count.group(1).replace(",", "")) if count else None}


def details(site: Site, ref: str) -> dict[str, Any]:
    """Fetch record `ref`'s page and read what it adds (see parse_details)."""
    time.sleep(DELAY)
    headers = {"User-Agent": fetch.USER_AGENT, "Accept": "text/html"}
    res = httpx.get(
        f"{site.list}/{ref}", headers=headers, timeout=fetch.TIMEOUT, follow_redirects=True
    )
    res.raise_for_status()
    return parse_details(res.text)
