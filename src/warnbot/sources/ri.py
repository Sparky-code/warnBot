"""Rhode Island: the Department of Labor and Training's WARN report.

The department's WARN page on dlt.ri.gov links one workbook, "Warn Report"
(about 40 kB). Its address carries the month of the upload and a name that
changes with each one (/sites/g/files/xkgbur571/files/2026-10/Warn%20Report
%20%281%29.xlsx when this was written), so a run reads the page first, takes
the link from it, and then reads the workbook a second later: two requests.
The host's robots.txt allowed the page to a GitHub runner. The site did not
answer requests from outside the United States, so this module was written
from copies a runner fetched.

The workbook has a sheet per recent year ("2026", "2025", "2024") and one
"Previous Years" sheet with the notices from 2009 to 2023. Each has a title
row ("Rhode Island WARN Report") and two blank rows above the header: WARN
Date, Date Received, Company Name (in the older sheet "Company Name (*
Denotes Covid 19 Related WARN)"), Location of Layoffs, Number Affected,
Effective Date, Closing Yes/No, Union Yes/No and Union Address. A run reads
the year sheets from last year on and any sheet not named for a year, and
keeps the rows whose WARN date is on or after 1 January of last year. Rhode
Island receives a handful of notices a year.

The WARN date is stored as the notice date and the date received as the
processed date. A location that is one of Rhode Island's 39 cities and
towns ("Pawtucket, RI", "Woonsocket ") is stored as the city; anything else
("Texas", "Rhode Island", "Cumberland/Woonsocket", a misspelt "Lincon") is
kept as typed in the address. "Closing Yes/No" becomes the type: "Yes"
(also "Yes - HQ Relocating") a closure, "No" a layoff, blank unknown. The
union columns are not read: the union address sometimes names the union's
officers. There is no county or industry.

A row is one notice. Rhode Island issues no notice number, so the filing is
taken to be the company and the WARN date, as for New York and Washington.
An update is a row of its own with its own date ("UPS (updated from
previous)", "16 (additional)"); nothing says which row it updates, so it is
a notice of its own. A number typed as additional is noted in the type
("Layoff (additional)"), so that company.group adds it to the notice it
updates rather than counting it in that notice's place.

The workbook is typed by hand:

- Cells end in stray spaces ("Hasbro, Inc. ", "Woonsocket "); all are
  trimmed. The old sheet marks COVID-19 notices with a trailing "*" on the
  company ("Santander*"), which is dropped.
- Dates are date cells, but some are text, some mistyped: "5/4/204" (the
  year is taken from the date received), "2108" for 2018 (a WARN date more
  than a year after the date received takes the year received). A row whose
  WARN date cannot be read is skipped.
- The effective date is a date cell or text ("5/25/26 - 6/6/26",
  "11/22/24 (or within 14 days after)"); the first full date is kept.
- The number affected is a number or text. "3 RI-Based Employees", "1
  (Remote worker)" and "16 (additional)" are read as their first number,
  "9,891 Remote Workers (2 from RI)" as the number from Rhode Island, and
  "Up to 587 - Relocation offered" as None.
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

STATE = "RI"
PAGE = "https://dlt.ri.gov/employers/worker-adjustment-and-retraining-notification-warn"
HISTORY_YEARS = 1  # whole years kept before the current one
DELAY = 1  # seconds between the page and the workbook
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_COLUMNS = 20  # the sheets claim 14 to 19 columns, nine of them used
HEADER_WITHIN = 10  # rows in which a sheet's header is looked for

# Sheet column (lower case) -> what it holds; None for columns read past.
# "Company Name (* Denotes Covid 19 Related WARN)" is read as "company name".
COLUMNS: dict[str, str | None] = {
    "warn date": "notice_date",
    "date received": "processed_date",
    "company name": "company",
    "location of layoffs": "location",
    "number affected": "employees",
    "effective date": "effective_date",
    "closing yes/no": "closing",
    "union yes/no": None,
    "union address": None,
}
REQUIRED = ("warn date", "company name")

# fmt: off
TOWNS = frozenset((
    "barrington", "bristol", "burrillville", "central falls", "charlestown", "coventry",
    "cranston", "cumberland", "east greenwich", "east providence", "exeter", "foster",
    "glocester", "hopkinton", "jamestown", "johnston", "lincoln", "little compton",
    "middletown", "narragansett", "new shoreham", "newport", "north kingstown",
    "north providence", "north smithfield", "pawtucket", "portsmouth", "providence",
    "richmond", "scituate", "smithfield", "south kingstown", "tiverton", "warren", "warwick",
    "west greenwich", "west warwick", "westerly", "woonsocket",
))
# fmt: on

_SHEET_YEAR = re.compile(r"\s*(20\d{2})\s*")
_DATE = re.compile(r"(?<![\d/])(\d{1,2})/(\d{1,2})/(\d+)(?![\d/])")
_FROM_RI = re.compile(r"\(\s*(\d[\d,]*)\s+from\s+RI\s*\)", re.IGNORECASE)
_LEADING = re.compile(r"(\d[\d,]*)")
_STATE_SUFFIX = re.compile(r",?\s*(?:RI|R\.I\.|Rhode Island)$", re.IGNORECASE)


def _text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value)).strip() if value is not None else ""


def _column(name: str) -> str:
    """A header cell as a key of COLUMNS: 'Company Name (* Denotes ...)' -> 'company name'."""
    return re.sub(r"\s*\(.*\)$", "", name)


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


def _notice_date(value: Any, received: str | None) -> str | None:
    """The WARN date, with a mistyped year ('204', '2108') read from the date received."""
    year = int(received[:4]) if received else None
    found = _date(value, year)
    if found and year and int(found[:4]) > year + 1:
        try:
            return dt.date.fromisoformat(found).replace(year=year).isoformat()
        except ValueError:
            return None
    return found


def _int(value: Any) -> int | None:
    """154, '3 RI-Based Employees' and '9,891 Remote Workers (2 from RI)' -> 154, 3 and 2.

    'Up to 587' and the like -> None.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value.is_integer() else None
    text = _text(value)
    match = _FROM_RI.search(text) or (_LEADING.match(text) if text[:1].isdigit() else None)
    return int(match.group(1).replace(",", "")) if match else None


def _closing(value: Any) -> str:
    """'Yes' and 'Yes - HQ Relocating' -> 'Closure'; 'No' -> 'Layoff'; anything else ''."""
    word = _text(value).lower()
    if word.startswith("yes"):
        return "Closure"
    if word.startswith("no"):
        return "Layoff"
    return ""


def _kind(record: dict[str, Any]) -> str:
    """The type, noting a number of workers typed as added: 'Layoff (additional)'.

    An update that adds workers to an earlier notice says so beside its number
    ("16 (additional)"); in the type, company.group adds it to that notice
    rather than putting it in the notice's place.
    """
    kind = _closing(record.get("closing"))
    if re.search(r"\badditional\b", _text(record.get("employees")), re.IGNORECASE):
        return f"{kind} (additional)".strip()
    return kind


def _place(value: Any) -> tuple[str | None, str]:
    """'Pawtucket, RI' -> ('Pawtucket', ''); anything but one RI town -> (None, as typed)."""
    typed = _text(value)
    town = _STATE_SUFFIX.sub("", typed).strip()
    if town.lower() in TOWNS:
        return town, ""
    return None, typed


def _records(sheet: Any) -> list[dict[str, Any]] | None:
    """A sheet's rows as dicts of raw cells, in order; None if it has no header row."""
    names: list[str] | None = None
    records: list[dict[str, Any]] = []
    for count, cells in enumerate(sheet.iter_rows(values_only=True, max_col=MAX_COLUMNS)):
        if names is None:
            if count >= HEADER_WITHIN:
                return None
            found = [_column(_text(cell).lower()) for cell in cells]
            if all(name in found for name in REQUIRED):
                names = found
                unknown = sorted({name for name in names if name} - set(COLUMNS))
                if unknown:
                    log.warning(
                        "Unrecognised Rhode Island column(s), ignored: %s", ", ".join(unknown)
                    )
            continue
        records.append(
            {key: c for n, c in zip(names, cells, strict=False) if (key := COLUMNS.get(n))}
        )
    return records if names is not None else None


def parse(data: bytes, since: dt.date | None = None) -> list[dict[str, Any]]:
    """Rows from the workbook's bytes, sheet by sheet; with `since`, those dated from it."""
    if not data.startswith(b"PK"):
        raise ValueError(
            f"Not a workbook (it starts {data[:40]!r}): is this Rhode Island's WARN report?"
        )
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", category=UserWarning, module="openpyxl")
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    floor = since.isoformat() if since else ""
    rows: list[dict[str, Any]] = []
    found = False
    for sheet in workbook.worksheets:
        named = _SHEET_YEAR.fullmatch(sheet.title)
        if named and since and int(named.group(1)) < since.year:
            found = True  # an old year's sheet: not read, but the workbook is the right one
            continue
        records = _records(sheet)
        if records is None:
            continue
        found = True
        for record in records:
            company = _text(record.get("company")).rstrip("* ").strip()
            if not company:
                continue
            received = _date(record.get("processed_date"))
            notice_date = _notice_date(record.get("notice_date"), received)
            if not notice_date:
                log.warning(
                    "Rhode Island row with WARN date %r skipped: %s",
                    record.get("notice_date"),
                    company,
                )
                continue
            if notice_date < floor:
                continue
            city, address = _place(record.get("location"))
            rows.append(
                {
                    "state": STATE,
                    "county": "",
                    "notice_date": notice_date,
                    "processed_date": received,
                    "effective_date": _date(record.get("effective_date")),
                    "company": company,
                    "layoff_closure": _kind(record),
                    "employees": _int(record.get("employees")),
                    "address": address,
                    "industry": None,
                    "city": city,
                    "region": None,
                    # No notice number is issued: the filing is the company and the date.
                    "notice_ref": f"{company} | {notice_date}",
                }
            )
    if not found:
        raise ValueError(
            "No sheet with the columns "
            + " and ".join(repr(name) for name in REQUIRED)
            + " in Rhode Island's WARN report"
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
    """The report's rows and where they came from.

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
        res = http.get(url, headers={"Accept": f"{XLSX}, */*;q=0.1"})
        res.raise_for_status()
    return parse(res.content, _since()), url
