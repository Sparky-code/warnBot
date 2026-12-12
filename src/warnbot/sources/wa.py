"""Washington: the Employment Security Department's WARN layoff and closure database.

ESD's WARN page on esd.wa.gov shows the database in a frame; the database
itself is a small application on the state's own host, fortress.wa.gov, and
that is what this source reads. It answers automated requests. There is no
file or export behind it and nothing on data.wa.gov: the notices are a table
of 15 to a page, newest received first, going back to January 2004 (105
pages when this was written). The next page is asked for the way the page's
own links ask, by posting the page's form back with the page number, so the
pages are read one after another, a second apart.

Reading all of it would be a hundred requests a run, so a run reads back to
1 January of the year before (about twenty pages) and stops at the first
page with nothing that recent. `read(since=None)` reads the whole database.

Each record is one line of a notice: the company, the "Location", the layoff
start date, the number of workers, closure or layoff, permanent or temporary
and the date ESD received the notice, which is the notice date here (the
state publishes no other). There is no county column, address or industry. The
location is typed freely: one city most often, but also lists of cities,
"Statewide", "Teleworking in State" and the like. One place is stored as the
city and one county as the county; anything else is kept as typed in the
address, the only free text a row has.

Washington issues no notice number. A notice that is partly permanent and
partly temporary is two records with the same company and received date, so
the filing is taken to be the company and the received date, as for New
York and Florida. Nothing in the table marks an amended notice; a company's
later filing has its own received date and is a notice of its own.

Recent records link to the notice itself (a PDF named by a random ID). The
link is not stored and the PDFs are never read: they carry the names and
phone numbers of the employer's contacts. The ID is no notice number either:
records before 2025 have none.
"""

from __future__ import annotations

import datetime as dt
import logging
import re
import time
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import httpx

from warnbot import fetch

log = logging.getLogger(__name__)

STATE = "WA"
PAGE = (
    "https://esd.wa.gov/employer-requirements/layoffs-and-employee-notifications/"
    "worker-adjustment-and-retraining-notification-warn-layoff-and-closure-database"
)
LIST = "https://fortress.wa.gov/esd/file/WARN/Public/SearchWARN.aspx"
TABLE_ID = "ucPSW_gvMain"
GRID = "ucPSW$gvMain"  # the table's name in the form, which its page links post back
SEARCH = "ucPSW$txtSearch"  # the form's search box, sent empty as a browser would
HISTORY_YEARS = 1  # whole years read before the current one
DELAY = 1  # seconds between requests; the host serves no robots.txt (it drops the request)
MAX_PAGES = 400  # far above the database's size; reaching it means the paging went wrong

# Table heading (lower case) -> what it holds; None for columns read past.
COLUMNS: dict[str, str | None] = {
    "company": "company",
    "location": "location",
    "layoff start date": "effective_date",
    "# of workers": "employees",
    "closure layoff": "closure",
    "type of layoff": "type",
    "received date": "notice_date",
    "notice": None,
}
REQUIRED = ("company", "received date")

_DATE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")
_PAGE_LINK = re.compile(r"__doPostBack\('([^']*)','Page\$(\d+)'\)")
_IN_STATE = re.compile(r",?\s+(?:WA|Washington)\.?$", re.IGNORECASE)
# Locations that are not one place: lists, and words for everywhere or nowhere.
_NOT_A_CITY = re.compile(
    r"[,/&;]|\b(?:and|or|statewide|various|multiple|several|locations?|sites?|remote"
    r"|virtual|telework\w*|state|washington|count(?:y|ies))\b",
    re.IGNORECASE,
)
_COUNTY = re.compile(r"[A-Za-z]+(?: [A-Za-z]+)? County", re.IGNORECASE)
_BLANK = {"", "not provided", "unknown", "n/a", "tbd"}


def _text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value)).strip() if value is not None else ""


def _date(value: Any) -> str | None:
    """The first 'M/D/YYYY' in the text, as an ISO date."""
    match = _DATE.search(str(value or ""))
    if not match:
        return None
    month, day, year = (int(part) for part in match.groups())
    try:
        return dt.date(year, month, day).isoformat()
    except ValueError:
        return None


def _int(value: Any) -> int | None:
    match = re.fullmatch(r"\s*(\d[\d,]*)\s*", str(value or ""))
    return int(match.group(1).replace(",", "")) if match else None


def _place(value: Any) -> tuple[str | None, str, str]:
    """(city, county, address) from the location.

    'Spokane Valley, WA' is a city and 'King County' a county. A location
    that is not one place ('Seattle, Spokane, Renton', 'Statewide') is kept
    as typed in the address.
    """
    location = _text(value)
    place = _IN_STATE.sub("", location).strip(" ,.")
    if place.lower() in _BLANK:
        return None, "", ""
    if _COUNTY.fullmatch(place):
        return None, place, ""
    if _NOT_A_CITY.search(place):
        return None, "", location
    return place, "", ""


class _Page(HTMLParser):
    """Collects the form's hidden fields and the notice table's cells and page links.

    The page links sit in a table of their own inside the notice table's first
    and last lines; only the notice table's own lines are kept as records.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.found = False
        self.hidden: dict[str, str] = {}
        self.headings: list[str] = []
        self.records: list[list[str]] = []
        self.current: int | None = None  # the page shown: the one number that is not a link
        self.links: set[int] = set()  # the pages the page links offer
        self._depth = 0  # open <table>s, counted from the notice table
        self._cells: list[str] | None = None
        self._heading = False
        self._buffer: list[str] | None = None
        self._span: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        at = dict(attrs)
        if tag == "input" and (at.get("type") or "").lower() == "hidden" and at.get("name"):
            self.hidden[str(at["name"])] = at.get("value") or ""
        elif tag == "table":
            if self._depth:
                self._depth += 1
            elif at.get("id") == TABLE_ID:
                self.found, self._depth = True, 1
        elif self._depth == 1 and tag == "tr":
            self._cells, self._heading = [], False
        elif self._depth == 1 and tag in ("td", "th") and self._cells is not None:
            self._buffer = []
            self._heading = self._heading or tag == "th"
        elif self._depth == 2 and tag == "a":
            match = _PAGE_LINK.search(at.get("href") or "")
            if match and match.group(1) == GRID:
                self.links.add(int(match.group(2)))
        elif self._depth == 2 and tag == "span":
            self._span = []

    def handle_endtag(self, tag: str) -> None:
        if tag == "table" and self._depth:
            self._depth -= 1
        elif self._depth == 1 and tag in ("td", "th") and self._buffer is not None:
            if self._cells is not None:
                self._cells.append(_text("".join(self._buffer)))
            self._buffer = None
        elif self._depth == 1 and tag == "tr" and self._cells is not None:
            if self._heading:
                self.headings = [cell.lower() for cell in self._cells]
            elif len(self._cells) > 1:  # a line of page links is one wide cell
                self.records.append(self._cells)
            self._cells = None
        elif self._depth == 2 and tag == "span" and self._span is not None:
            number = _text("".join(self._span))
            if number.isdigit():
                self.current = int(number)
            self._span = None

    def handle_data(self, data: str) -> None:
        if self._depth == 1 and self._buffer is not None:
            self._buffer.append(data)
        elif self._depth == 2 and self._span is not None:
            self._span.append(data)


def _read(html: str) -> _Page:
    page = _Page()
    page.feed(html)
    page.close()
    if not page.found:
        raise ValueError(f"No notice table ({TABLE_ID}) in the page from {LIST}")
    return page


def _rows(page: _Page) -> list[dict[str, Any]]:
    if not page.headings and not page.records:
        return []
    names = page.headings
    missing = [name for name in REQUIRED if name not in names]
    if missing:
        raise ValueError(f"The notice table from {LIST} lacks column(s): {', '.join(missing)}")
    unknown = sorted({name for name in names if name} - set(COLUMNS))
    if unknown:
        log.warning("Unrecognised Washington table column(s), ignored: %s", ", ".join(unknown))
    rows: list[dict[str, Any]] = []
    for cells in page.records:
        record = {COLUMNS.get(n): c for n, c in zip(names, cells, strict=False) if COLUMNS.get(n)}
        company = _text(record.get("company"))
        notice_date = _date(record.get("notice_date"))
        if not company or not notice_date:
            continue
        city, county, address = _place(record.get("location"))
        rows.append(
            {
                "state": STATE,
                "county": county,
                "notice_date": notice_date,
                "processed_date": None,
                "effective_date": _date(record.get("effective_date")),
                "company": company,
                # 'Layoff' and 'Permanent' -> 'Layoff Permanent', California's form.
                "layoff_closure": _text(f"{record.get('closure', '')} {record.get('type', '')}"),
                "employees": _int(record.get("employees")),
                "address": address,
                "industry": None,
                "city": city,
                "region": None,
                # No notice number is issued. The permanent and the temporary
                # part of one filing are two records: the filing is the
                # company and the date the state received it.
                "notice_ref": f"{company} | {notice_date}",
            }
        )
    return rows


def parse(html: str) -> list[dict[str, Any]]:
    """Rows from one page of the table; records without a company or received date are skipped."""
    return _rows(_read(html))


def _since() -> dt.date:
    """1 January of the year before the current one."""
    return dt.date(dt.datetime.now(dt.UTC).year - HISTORY_YEARS, 1, 1)


def read(since: dt.date | None, url: str = LIST) -> tuple[list[dict[str, Any]], int]:
    """Rows received on or after `since` (every row for None), and the pages read.

    The table is newest first, so reading stops at the first page with no
    row that recent, or at the last page.
    """
    floor = since.isoformat() if since else ""
    rows: list[dict[str, Any]] = []
    headers = {"User-Agent": fetch.USER_AGENT, "Accept": "text/html"}
    with httpx.Client(headers=headers, timeout=fetch.TIMEOUT, follow_redirects=True) as http:
        res = http.get(url)
        for count in range(1, MAX_PAGES + 1):
            res.raise_for_status()
            page = _read(res.text)
            recent = [row for row in _rows(page) if row["notice_date"] >= floor]
            rows.extend(recent)
            current = page.current or 1
            if not recent or current + 1 not in page.links:
                return rows, count
            form = {
                **page.hidden,
                "__EVENTTARGET": GRID,
                "__EVENTARGUMENT": f"Page${current + 1}",
                SEARCH: "",
            }
            time.sleep(DELAY)
            res = http.post(str(res.url), data=form)
            res.raise_for_status()
            if (_read(res.text).current or 1) <= current:
                raise ValueError(f"{LIST} did not move on from page {current}")
    raise ValueError(f"{LIST} has more than {MAX_PAGES} pages: the paging went wrong")


def load(
    url: str | None = None, file: str | Path | None = None
) -> tuple[list[dict[str, Any]], str]:
    """The table's rows and where they came from (one saved page, or the table's URL)."""
    if file:
        return parse(Path(file).read_text(encoding="utf-8")), str(file)
    origin = url or LIST
    rows, pages = read(_since(), origin)
    log.info("Read %d page(s) of the Washington WARN table", pages)
    return rows, origin
