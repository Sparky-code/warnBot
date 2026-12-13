"""Arizona: the WARN search of Arizona Job Connection.

The Department of Economic Security lists the WARN notices it receives in
Arizona Job Connection (azjobconnection.gov), the state's own job bank,
which it runs under the ARIZONA@WORK name. The "WARN Search" there (PAGE) is
a form, and its answer is a table of 25 notices to a page with no file or
export behind it. A run sends the form's own search with one filter, the
notice date from 1 January of the year before, sorted by notice date the
way the table's own heading link sorts it, and follows each page's "Next"
link, two seconds apart: five requests for 112 notices when this was
written. Sorted oldest first, a notice filed during a run lands on the last
page. `read(since=None)` reads the whole list.

The host's robots.txt keeps bots out of /search/jobs and /search/resumes
only. The department's own sites, des.az.gov and arizonaatwork.com, answer
automated requests with a Cloudflare challenge (403) and are never read.

Each record is one notice at one of an employer's sites:

    Employer       the company; its link leads to the record, /search/warn_lookups/843
    City, ZIP      of the address the employer gave, which for a company
                   based elsewhere is an office in another state
    LWIB Area      the local workforce area handling the notice, such as
                   "5 - ARIZONA@WORK - City of Phoenix"
    Notice Date    "Jan 14, 2025"
    WARN Type      "WARN" on every record the search returns

The number in a record's link is the system's own ID for it and is the
notice_ref here. A filing that covers three sites is three records with
three IDs, and so three notices, as for Illinois. A record the department
corrects keeps its ID, so a changed date or name becomes a further row of
the same notice and not a second notice.

The table has no number of workers, no layoff date and nothing that tells a
closure from a layoff, so those are empty. The number of workers and the
street address are on each record's own page, one request per notice (over
a hundred a run), which is why they are not read. The city and ZIP are
stored together as the address. The city is stored as the city only when
the ZIP is an Arizona one (85 or 86): "Oakland 94612" is where the company
is, not where the layoff is. The workforce area is stored as the region
("City of Phoenix"), and as the county too where it lies in one county. The
table holds no contact details.
"""

from __future__ import annotations

import datetime as dt
import logging
import re
import time
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

import httpx

from warnbot import fetch

log = logging.getLogger(__name__)

STATE = "AZ"
PAGE = "https://www.azjobconnection.gov/search/warn_lookups/new"
LIST = "https://www.azjobconnection.gov/search/warn_lookups"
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

# Workforce areas that lie in one county (lower case). The others span several.
COUNTIES = {
    "city of phoenix": "Maricopa County",
    "maricopa county": "Maricopa County",
    "pima": "Pima County",
    "pinal": "Pinal County",
    "coconino county": "Coconino County",
    "santa cruz county": "Santa Cruz County",
    "yavapai county": "Yavapai County",
    "yuma county": "Yuma County",
}

_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_DATE = re.compile(r"\b([A-Za-z]{3})[a-z]*\.? (\d{1,2}), (\d{4})\b")
_RECORD = re.compile(r"/search/warn_lookups/(\d+)$")
_AREA = re.compile(r"^(?:\d+\s*-\s*)?(?:ARIZONA@WORK\s*-\s*)?", re.IGNORECASE)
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


def _read(html: str) -> _Page:
    page = _Page()
    page.feed(html)
    page.close()
    if not page.headings and _NO_MATCHES not in _text(" ".join(page.text)).lower():
        raise ValueError(f"No notice table in the page from {LIST}")
    return page


def _rows(page: _Page) -> list[dict[str, Any]]:
    if not page.headings:
        return []  # the search found nothing
    names = page.headings
    missing = [name for name in REQUIRED if name not in names]
    if missing:
        raise ValueError(f"The notice table from {LIST} lacks column(s): {', '.join(missing)}")
    unknown = sorted({name for name in names if name} - set(COLUMNS))
    if unknown:
        log.warning("Unrecognised Arizona table column(s), ignored: %s", ", ".join(unknown))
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
                "state": STATE,
                "county": COUNTIES.get(area.lower(), ""),
                "notice_date": notice_date,
                "processed_date": None,
                "effective_date": None,
                "company": company,
                "layoff_closure": "",
                "employees": None,
                "address": _text(f"{city} {zipcode}"),
                "industry": None,
                # An address outside Arizona is the company's, not the layoff's.
                "city": city if city and zipcode.startswith(("85", "86")) else None,
                "region": area or None,
                # The system's own ID for the record; one per site of a filing.
                "notice_ref": ref or f"{company} | {notice_date}",
            }
        )
    return rows


def parse(html: str) -> list[dict[str, Any]]:
    """Rows from one page of the table; records without a company or a notice date are skipped."""
    return _rows(_read(html))


def _since() -> dt.date:
    """1 January of the year before the current one."""
    return dt.date(dt.datetime.now(dt.UTC).year - HISTORY_YEARS, 1, 1)


def read(since: dt.date | None, url: str = LIST) -> tuple[list[dict[str, Any]], int]:
    """Rows with a notice date on or after `since` (every row for None), and the pages read.

    The pages are read by their "Next" links until a page has none.
    """
    params = {**QUERY, **({SINCE: since.isoformat()} if since else {})}
    floor = since.isoformat() if since else ""
    found: dict[str, dict[str, Any]] = {}
    headers = {"User-Agent": fetch.USER_AGENT, "Accept": "text/html"}
    with httpx.Client(headers=headers, timeout=fetch.TIMEOUT, follow_redirects=True) as http:
        res = http.get(url, params=params)
        for count in range(1, MAX_PAGES + 1):
            res.raise_for_status()
            page = _read(res.text)
            for row in _rows(page):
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
    url: str | None = None, file: str | Path | None = None
) -> tuple[list[dict[str, Any]], str]:
    """The table's rows and where they came from (one saved page, or the search's URL)."""
    if file:
        return parse(Path(file).read_text(encoding="utf-8")), str(file)
    origin = url or LIST
    rows, pages = read(_since(), origin)
    log.info("Read %d page(s) of the Arizona WARN search", pages)
    return rows, origin
