"""Montana: the Department of Labor & Industry's list of WARN notices.

The department's WARN page on wsd.dli.mt.gov links one small workbook, "WARN
Notices 2015 - 2026" (about 14 kB). The file is renamed at each update
(warn-notices-updated-november-2026.xlsx when this was written), so a run
reads the page first, takes the link from it, and then reads the workbook a
second later: two requests. The host serves no robots.txt (404). It answers
406 when the workbook is asked for as "text/html", so the request says it
accepts a spreadsheet.

The workbook has one sheet with every notice since 2015, newest year first:
Year, Date of Notice, Name of Company, County, Industry, Date of Impact and
Number of Employees Affected. Montana receives a handful of notices a year.
The whole file comes in one request, but a run keeps only the rows dated on
or after 1 January of the year before the current one, like the sources that
have to page back.

A row is one notice, or one stage of one: a notice with two dates of impact
is two rows with the same company and notice date. Montana issues no notice
number, so the filing is taken to be the company and the notice date, as
for New York and Washington. Nothing marks an amended notice; a company's
later filing has its own date and is a notice of its own. There is no
address, city or type of layoff.

The sheet is typed by hand:

- The year is written on the first row of each year's block only, with
  blank rows between the blocks.
- The date of notice is a date cell. One is text with a mistyped year
  ("11/17/225"): where the month and day can be read and the year cannot,
  the year of the row's block is used. A row with no readable date is
  skipped.
- The date of impact is a date cell or text ("5/22/2025, 5/29/2025,
  6/5/2025", "Sept-April", "12/31/202"); the first full date is kept, and
  None where there is none.
- The number affected is a number or text ("up to 300", "Over 100", "MT #
  unknown"); only a plain number is read, the rest are None.
- The county is one of Montana's counties, stored as "Cascade County"
  (California's form), or something else, kept as typed: a list
  ("Ravalli/Pondera/Hill"), "Multiple - Eastern MT", a town. "Unknown" is
  left empty.
"""

from __future__ import annotations

import datetime as dt
import io
import logging
import re
import time
import warnings
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx
from openpyxl import load_workbook

from warnbot import fetch

log = logging.getLogger(__name__)

STATE = "MT"
PAGE = "https://wsd.dli.mt.gov/wioa/related-links/warn-notice-page"
HISTORY_YEARS = 1  # whole years kept before the current one
DELAY = 1  # seconds between the page and the workbook
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_COLUMNS = 40
HEADER_WITHIN = 10  # rows in which the sheet's header is looked for

# Sheet column (lower case) -> what it holds.
COLUMNS = {
    "year": "year",
    "date of notice": "notice_date",
    "name of company": "company",
    "county": "county",
    "industry": "industry",
    "date of impact": "effective_date",
    "number of employees affected": "employees",
}
REQUIRED = ("date of notice", "name of company")

# fmt: off
COUNTIES = frozenset((
    "beaverhead", "big horn", "blaine", "broadwater", "carbon", "carter", "cascade",
    "chouteau", "custer", "daniels", "dawson", "deer lodge", "fallon", "fergus", "flathead",
    "gallatin", "garfield", "glacier", "golden valley", "granite", "hill", "jefferson",
    "judith basin", "lake", "lewis and clark", "liberty", "lincoln", "madison", "mccone",
    "meagher", "mineral", "missoula", "musselshell", "park", "petroleum", "phillips",
    "pondera", "powder river", "powell", "prairie", "ravalli", "richland", "roosevelt",
    "rosebud", "sanders", "sheridan", "silver bow", "stillwater", "sweet grass", "teton",
    "toole", "treasure", "valley", "wheatland", "wibaux", "yellowstone",
))
# fmt: on

_DATE = re.compile(r"(?<![\d/])(\d{1,2})/(\d{1,2})/(\d+)(?![\d/])")


def _text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value)).strip() if value is not None else ""


def _date(value: Any, year: int | None = None) -> str | None:
    """A date cell, or the first full 'M/D/YYYY' in the text, as an ISO date.

    With `year`, a typed date whose year is not two or four digits takes it.
    """
    if isinstance(value, dt.datetime):
        value = value.date()
    if isinstance(value, dt.date):
        return value.isoformat()
    for match in _DATE.finditer(_text(value)):
        month, day = int(match.group(1)), int(match.group(2))
        written = match.group(3)
        if len(written) == 4:
            found = int(written)
        elif len(written) == 2:
            found = int(written) + 2000
        elif year:
            found = year
        else:
            continue
        try:
            return dt.date(found, month, day).isoformat()
        except ValueError:
            continue
    return None


def _int(value: Any) -> int | None:
    """77 and '1,250' -> 77 and 1250; 'up to 300' and the like -> None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value.is_integer() else None
    text = _text(value).replace(",", "")
    return int(text) if text.isdigit() else None


def _year(value: Any) -> int | None:
    found = _int(value)
    return found if found and 1900 < found < 2200 else None


def _county(value: Any) -> str:
    """'Cascade' -> 'Cascade County' for a Montana county; anything else as typed."""
    name = _text(value)
    if name.lower() == "unknown":
        return ""
    if name.lower().replace("&", "and") in COUNTIES:
        return f"{name} County"
    return name


def _records(sheet: Any) -> list[dict[str, Any]] | None:
    """A sheet's rows as dicts of raw cells, in order; None if it has no header row."""
    names: list[str] | None = None
    records: list[dict[str, Any]] = []
    for count, cells in enumerate(sheet.iter_rows(values_only=True, max_col=MAX_COLUMNS)):
        if names is None:
            if count >= HEADER_WITHIN:
                return None
            found = [_text(cell).lower() for cell in cells]
            if all(name in found for name in REQUIRED):
                names = found
                unknown = sorted({name for name in names if name} - set(COLUMNS))
                if unknown:
                    log.warning("Unrecognised Montana column(s), ignored: %s", ", ".join(unknown))
            continue
        records.append({COLUMNS[n]: c for n, c in zip(names, cells, strict=False) if n in COLUMNS})
    return records if names is not None else None


def parse(data: bytes, since: dt.date | None = None) -> list[dict[str, Any]]:
    """Rows from the workbook's bytes, in the sheet's order; with `since`, those dated from it."""
    if not data.startswith(b"PK"):
        raise ValueError(
            f"Not a workbook (it starts {data[:40]!r}): is this Montana's list of WARN notices?"
        )
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", category=UserWarning, module="openpyxl")
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    records = next((found for s in workbook.worksheets if (found := _records(s)) is not None), None)
    if records is None:
        raise ValueError(
            "No sheet with the columns "
            + " and ".join(repr(name) for name in REQUIRED)
            + " in Montana's list of WARN notices"
        )
    floor = since.isoformat() if since else ""
    rows: list[dict[str, Any]] = []
    year: int | None = None
    for record in records:
        year = _year(record.get("year")) or year
        company = _text(record.get("company"))
        if not company:
            continue
        notice_date = _date(record.get("notice_date"), year)
        if not notice_date:
            log.warning(
                "Montana row with notice date %r skipped: %s", record.get("notice_date"), company
            )
            continue
        if notice_date < floor:
            continue
        rows.append(
            {
                "state": STATE,
                "county": _county(record.get("county")),
                "notice_date": notice_date,
                "processed_date": None,
                "effective_date": _date(record.get("effective_date")),
                "company": company,
                "layoff_closure": "",
                "employees": _int(record.get("employees")),
                "address": "",
                "industry": _text(record.get("industry")) or None,
                "city": None,
                "region": None,
                # No notice number is issued. A notice with two dates of
                # impact is two rows: the filing is the company and the date.
                "notice_ref": f"{company} | {notice_date}",
            }
        )
    return rows


class _Links(HTMLParser):
    """Every link of a page as (href, its text)."""

    def __init__(self) -> None:
        super().__init__()
        self.links: list[tuple[str, str]] = []
        self._href: str | None = None
        self._label: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a":
            self._close()
            self._href = dict(attrs).get("href") or None
            self._label = []

    def handle_data(self, data: str) -> None:
        if self._href is not None:
            self._label.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "a":
            self._close()

    def _close(self) -> None:
        if self._href is not None:
            self.links.append((self._href, _text(" ".join(self._label))))
        self._href = None


def find(html: str, base: str = PAGE) -> str:
    """The workbook's address, from the WARN page's link to an .xlsx about WARN notices."""
    parser = _Links()
    parser.feed(html)
    parser.close()
    for href, label in parser.links:
        link = urljoin(base, href.strip())
        if urlsplit(link).path.lower().endswith(".xlsx") and "warn" in f"{href} {label}".lower():
            if urlsplit(link).hostname != urlsplit(base).hostname:
                raise ValueError(f"The WARN link on {base} leads off the agency's site: {link}")
            return link
    raise ValueError(f"No link to a workbook of WARN notices on {base}")


def _since() -> dt.date:
    """1 January of the year before the current one."""
    return dt.date(dt.datetime.now(dt.UTC).year - HISTORY_YEARS, 1, 1)


def load(
    url: str | None = None, file: str | Path | None = None
) -> tuple[list[dict[str, Any]], str]:
    """The list's rows and where they came from.

    A saved workbook is read whole. Otherwise the rows since 1 January of
    last year are read from the workbook the WARN page links, or from `url`
    if the workbook's own address is given.
    """
    if file:
        return parse(Path(file).read_bytes()), str(file)
    headers = {"User-Agent": fetch.USER_AGENT}
    with httpx.Client(headers=headers, timeout=fetch.TIMEOUT, follow_redirects=True) as http:
        if not url:
            page = http.get(PAGE, headers={"Accept": "text/html"})
            page.raise_for_status()
            url = find(page.text, str(page.url))
            time.sleep(DELAY)
        # The host answers 406 to a request for the workbook as text/html.
        res = http.get(url, headers={"Accept": f"{XLSX}, */*;q=0.1"})
        res.raise_for_status()
    return parse(res.content, _since()), url
