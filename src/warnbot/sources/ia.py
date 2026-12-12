"""Iowa: Iowa Workforce Development's WARN log.

The agency's WARN page on workforce.iowa.gov links one workbook, "WARN Log
(Microsoft Excel File)", about 220 kB. Its address is a media number that
changes when the file is replaced (/media/1190/download when this was
written), so a run reads the page first, takes the link from it, and then
reads the workbook a second later: two requests. The site's robots.txt is
the stock Drupal one and disallows neither path. The agency's notices page
also shows the log through a dashboard on Tableau Public; that is a third
party's system and is never read.

The workbook has a sheet per year ("2026", "2025", ... back to 2022) and a
hidden, headerless "Sheet2" of leftovers, which is ignored. A run reads the
sheets for this year and last year only. Each sheet has a title row ("Iowa
WARN Log", "Updated: 12-01-2026") above the header: Company, Address (or
"Address Line 1"), City, County, St, ZIP, Notice Type, Emp #, Notice Date,
Layoff Date, Local Workforce Area and Industry. The workforce area is stored
as the region, the county as "Polk County" (California's form), the street
address alone as the address; the state and ZIP are read past, and the
county of a site outside Iowa (one row is in South Dakota) is left as typed.

A row is one worksite of one notice on one layoff date: a notice that lets
people go in stages is a row per date, each with its own number, and a
notice for several sites is a row per site. Iowa issues no notice number,
so the filing is taken to be the company and the notice date, as for New
York and Washington; `notice_ref` leaves out the rest, so the rows of one
filing are one notice.

An amendment is a row (or rows) of its own, with its own notice date and a
notice type such as "Amendment - Additional Employees", "Amendment - Change
in Number" or "Amendment - Change in Date". Nothing in the log says which
earlier notice it amends, so it is recorded as a further notice beside the
original, as for Ohio, and the notice type, kept as typed, says what it is.
Its number is what the agency typed: the additional employees, the changed
number, or 0 for a change of date alone.

The log is typed by hand:

- Cells end in stray spaces ("Closing ", "IA "), so the same company can be
  typed with and without one; all are trimmed.
- The notice date is a date cell in some rows and text ("01/06/2025") in
  others, within one column. A row whose notice date cannot be read is
  skipped.
- The last row of the 2025 sheet is a 2026 notice that the 2026 sheet has
  too. Rows are returned as they are, under their own date whatever the
  sheet, and the store keeps one.
- County names are sometimes misspelt ("Pollk"); they are kept as typed.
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

STATE = "IA"
PAGE = "https://workforce.iowa.gov/employers/resources/warn"
HISTORY_YEARS = 1  # whole years read before the current one
DELAY = 1  # seconds between the page and the workbook
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_COLUMNS = 40  # one sheet claims 16,000 columns, all but twelve empty
HEADER_WITHIN = 10  # rows in which a sheet's header is looked for

# Sheet column (lower case) -> what it holds; None for columns read past.
COLUMNS: dict[str, str | None] = {
    "company": "company",
    "address": "address",
    "address line 1": "address",
    "city": "city",
    "county": "county",
    "st": "st",
    "zip": None,
    "notice type": "type",
    "emp #": "employees",
    "notice date": "notice_date",
    "layoff date": "effective_date",
    "local workforce area": "region",
    "industry": "industry",
}
REQUIRED = ("company", "notice date")

_SHEET_YEAR = re.compile(r"\s*(20\d{2})\s*")
_DATE = re.compile(r"(?<![\d/])(\d{1,2})/(\d{1,2})/(\d{4}|\d{2})(?!\d)")
_WORKBOOK = re.compile(r"/media/\d+/download\b")


def _text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value)).strip() if value is not None else ""


def _date(value: Any) -> str | None:
    """A date cell, or the first 'M/D/YYYY' in the text, as an ISO date."""
    if isinstance(value, dt.datetime):
        value = value.date()
    if isinstance(value, dt.date):
        return value.isoformat()
    for match in _DATE.finditer(_text(value)):
        month, day, written = (int(part) for part in match.groups())
        try:
            return dt.date(written + 2000 if written < 100 else written, month, day).isoformat()
        except ValueError:
            continue
    return None


def _int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value.is_integer() else None
    text = _text(value).replace(",", "")
    return int(text) if text.isdigit() else None


def _county(value: Any, st: str) -> str:
    """'Polk' -> 'Polk County', the form California's report uses; as typed outside Iowa."""
    name = _text(value)
    if not name or st.upper() not in ("", STATE) or name.lower().endswith("county"):
        return name
    return f"{name} County"


def _records(sheet: Any) -> list[dict[str, Any]] | None:
    """A sheet's rows as dicts of raw cells, in order; None if it has no header row."""
    names: list[str] | None = None
    records: list[dict[str, Any]] = []
    for count, cells in enumerate(sheet.iter_rows(values_only=True, max_col=MAX_COLUMNS)):
        if names is None:
            if count >= HEADER_WITHIN:
                return None
            if cells and _text(cells[0]).lower() == "company":
                names = [_text(cell).lower() for cell in cells]
                missing = [name for name in REQUIRED if name not in names]
                if missing:
                    raise ValueError(
                        f"Sheet {sheet.title!r} of the Iowa WARN log no longer has"
                        f" column(s): {', '.join(missing)}"
                    )
                unknown = sorted({name for name in names if name} - set(COLUMNS))
                if unknown:
                    log.warning(
                        "Unrecognised Iowa column(s) in %r, ignored: %s",
                        sheet.title,
                        ", ".join(unknown),
                    )
            continue
        record = {
            field: cell
            for name, cell in zip(names, cells, strict=False)
            if (field := COLUMNS.get(name))
        }
        if _text(record.get("company")):
            records.append(record)
    return records if names is not None else None


def parse(data: bytes, since: dt.date | None = None) -> list[dict[str, Any]]:
    """Rows from the workbook's bytes, newest sheet first as in the file.

    With `since`, only the sheets of that year and later are read, and of
    them only the rows dated on or after it; without, every year's sheet.
    """
    if not data.startswith(b"PK"):
        raise ValueError(f"Not a workbook (it starts {data[:40]!r}): is this the Iowa WARN log?")
    floor = since.isoformat() if since else ""
    rows: list[dict[str, Any]] = []
    read = 0
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", category=UserWarning, module="openpyxl")
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    for sheet in workbook.worksheets:
        named = _SHEET_YEAR.fullmatch(sheet.title)
        if not named:
            log.info("Iowa sheet %r is not a year of notices, skipped", sheet.title)
            continue
        if since and int(named.group(1)) < since.year:
            continue
        records = _records(sheet)
        if records is None:
            log.warning("Iowa sheet %r has no header row, skipped", sheet.title)
            continue
        read += 1
        for record in records:
            company = _text(record["company"])
            notice_date = _date(record.get("notice_date"))
            if not notice_date:
                log.warning(
                    "Iowa row in %r with notice date %r skipped: %s",
                    sheet.title,
                    record.get("notice_date"),
                    company,
                )
                continue
            if notice_date < floor:
                continue
            rows.append(
                {
                    "state": STATE,
                    "county": _county(record.get("county"), _text(record.get("st"))),
                    "notice_date": notice_date,
                    "processed_date": None,
                    "effective_date": _date(record.get("effective_date")),
                    "company": company,
                    # 'Closing', 'Mass Layoff' or what an amendment changes, as typed.
                    "layoff_closure": _text(record.get("type")),
                    "employees": _int(record.get("employees")),
                    "address": _text(record.get("address")),
                    "industry": _text(record.get("industry")) or None,
                    "city": _text(record.get("city")) or None,
                    "region": _text(record.get("region")) or None,
                    # No notice number is issued. A filing is a row per site
                    # and per layoff date: it is the company and the notice
                    # date. An amendment has its own date and is its own notice.
                    "notice_ref": f"{company} | {notice_date}",
                }
            )
    if not read:
        wanted = f" for {since.year} or later" if since else ""
        raise ValueError(f"No sheet of notices named for a year{wanted} in the Iowa WARN log")
    return rows


class _Links(HTMLParser):
    """Every link of a page as (href, what it is called: its aria-label and its text)."""

    def __init__(self) -> None:
        super().__init__()
        self.links: list[tuple[str, str]] = []
        self._href: str | None = None
        self._label: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a":
            self._close()
            found = dict(attrs)
            self._href = found.get("href") or None
            self._label = [found.get("aria-label") or ""]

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
    """The workbook's address, from the WARN page's "WARN Log" link."""
    parser = _Links()
    parser.feed(html)
    parser.close()
    for href, label in parser.links:
        if _WORKBOOK.search(href) and "warn log" in label.lower():
            link = urljoin(base, href)
            if urlsplit(link).hostname != urlsplit(base).hostname:
                raise ValueError(f"The WARN Log link on {base} leads off the agency's site: {link}")
            return link
    raise ValueError(f"No WARN Log link to a /media/<number>/download file on {base}")


def _since() -> dt.date:
    """1 January of the year before the current one."""
    return dt.date(dt.datetime.now(dt.UTC).year - HISTORY_YEARS, 1, 1)


def load(
    url: str | None = None, file: str | Path | None = None
) -> tuple[list[dict[str, Any]], str]:
    """The log's rows and where they came from.

    A saved workbook is read whole. Otherwise this year's and last year's
    sheets are read from the workbook the WARN page links, or from `url` if
    the workbook's own address is given.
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
        res = http.get(url, headers={"Accept": f"{XLSX}, */*;q=0.1"})
        res.raise_for_status()
    return parse(res.content, _since()), url
