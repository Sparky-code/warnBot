"""Virginia: Virginia Works' list of WARN notices (the Rapid Response program).

Virginia Works, the state's workforce agency, took the list over from the
Virginia Employment Commission and publishes it as one table on
virginiaworks.gov. The page answers automated requests and, unfiltered,
carries every notice from mid-2010 on (about 1,100), so it is read whole
each run: one request. The site's robots.txt asks for ten seconds between
requests, which a single request a run never comes near. It also bars AI
crawlers by name; warnBot is an ordinary bot and reads it as one. The page also
offers the table as a CSV, but that file is written afresh under a new name
for each visit, drops the address and loses the commas inside its values, so
the table itself is read.

Each record is one worksite, or one group of them:

    Company               the name, then the address the employer gave
    Notice Date           stored as the notice date; there is no received date
    Impact Date           the effective date
    Employees Affected    0 where the agency typed no number, stored as None
    Location              "Roanoke, VA": the place of the layoff, stored as the city
    Notice Type           "Layoff", "Closure", "Permanent Reduction", or several

The address is the employer's own and can be a head office in another state
("San Antonio, TX" for a layoff located "Statewide, VA"); the location is
what says where the jobs are. It is typed by hand: often one city, sometimes
a list ("Fairfax, Alexandria & Reston"), a county or "Statewide", and it is
kept as typed, less the state. Virginia reports no county, industry or
region.

Virginia issues no notice number. A filing that covers several worksites is
listed as several records with the same company and notice date, so that
pair is the notice, as for Florida and New York. Where the agency writes
the site into the name instead ("Wellmore Energy Company, LLC (Elk Creek)"),
each site is a notice of its own; nothing in the list says otherwise. A
rescinded notice is retitled in place ("AeroFarms, Inc. - Rescinded"); the
label is kept in the company and left out of the notice's reference, so the
retitled record joins the notice it withdraws. Some recent names link to the
filed letter (a PDF); too few do for the link to identify a notice.

The contact person and the collective bargaining unit (which names union
officers and their addresses) are read past and never stored.
"""

from __future__ import annotations

import datetime as dt
import logging
import re
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import httpx

from warnbot import fetch

log = logging.getLogger(__name__)

STATE = "VA"
PAGE = "https://virginiaworks.gov/im-an-employer/retain-and-grow/warn-notices/"
TABLE_ID = "warn-notice-table"

# Column heading -> what it holds; None for columns read past.
COLUMNS: dict[str, str | None] = {
    "Company": "company",
    "Notice Date": "notice_date",
    "Impact Date": "effective_date",
    "Employees Affected": "employees",
    "Location": "city",
    "Notice Type": "layoff_closure",
    "Contact Person": None,
    "Collective Bargaining Unit": None,
}
REQUIRED = ("Company", "Notice Date")

_DATE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")
# "AeroFarms, Inc. - Rescinded", "JELD-WEN-rescinded", "Grucci, Inc. *notice rescinded"
_RESCINDED = re.compile(r"[\s*-]*(?:notice\s+)?rescinded\W*$", re.IGNORECASE)
_STATE = re.compile(r"(?:,\s*|\s+)[A-Za-z]{2}$")  # the state the location ends with
_VA = re.compile(r",\s*VA$", re.IGNORECASE)  # a second one, typed into the city


def _text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value)).strip() if value is not None else ""


def _date(value: Any) -> str | None:
    """'11/13/2026' -> '2026-11-13'."""
    match = _DATE.search(str(value or ""))
    if not match:
        return None
    month, day, year = (int(part) for part in match.groups())
    try:
        return dt.date(year, month, day).isoformat()
    except ValueError:
        return None


def _int(value: Any) -> int | None:
    """'58' and '1,250' -> 58 and 1250; '0' and anything else -> None."""
    match = re.fullmatch(r"\s*(\d[\d,]*)\s*", str(value or ""))
    return (int(match.group(1).replace(",", "")) or None) if match else None


def _city(value: Any) -> str | None:
    """'Roanoke, VA' -> 'Roanoke'; 'Sandston, VA, VA' -> 'Sandston'; ', VA' -> None."""
    place = _VA.sub("", _STATE.sub("", _text(value))).strip(" ,")
    return place or None


class _Table(HTMLParser):
    """The notice table: its headings and, for each record, each cell as lines."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.found = False
        self.headings: list[str] = []
        self.records: list[list[list[str]]] = []  # row -> cell -> lines
        self._depth = 0  # > 0 inside the table
        self._section = ""
        self._cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "table":
            if self._depth or dict(attrs).get("id") == TABLE_ID:
                self._depth += 1
                self.found = True
            return
        if not self._depth:
            return
        if tag in ("thead", "tbody"):
            self._section = tag
        elif tag == "tr" and self._section == "tbody":
            self.records.append([])
        elif tag in ("td", "th"):
            self._cell = [""]
        elif tag == "br" and self._cell is not None:
            self._cell.append("")

    def handle_endtag(self, tag: str) -> None:
        if not self._depth:
            return
        if tag == "table":
            self._depth -= 1
        elif tag in ("td", "th") and self._cell is not None:
            lines = [_text(line) for line in self._cell]
            if self._section == "thead":
                self.headings.append(" ".join(filter(None, lines)))
            elif self._section == "tbody" and self.records:
                self.records[-1].append(lines)
            self._cell = None
        elif tag in ("thead", "tbody"):
            self._section = ""

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell[-1] += data


def _placeholder(read_on: dt.date | None) -> set[str]:
    """The impact dates that stand for none on a page read on `read_on`.

    Where a notice has no impact date, the page prints the day it is shown
    (Haynes Furniture's and AeroFarms' records did so every day in December
    2026), so such a date changes from run to run and the record was taken
    for a new one each time. The day printed is the UTC day of the request
    (02:05 UTC read as that day, not the evening before in Virginia), so only
    that exact day is read as no date. A notice whose real impact date is
    the day of a run is read without it that one day; the grouping and the
    site treat that undated row as the same layoff, not a further one.
    """
    if read_on is None:
        return set()
    return {read_on.isoformat()}


def parse(html: str, read_on: dt.date | None = None) -> list[dict[str, Any]]:
    """Rows from the page's HTML; records without a company or a notice date are skipped.

    `read_on`: the day the page was fetched, to tell its placeholder impact
    date from a real one (see `_placeholder`).
    """
    placeholder = _placeholder(read_on)
    table = _Table()
    table.feed(html)
    table.close()
    if not table.found:
        raise ValueError(f"No notice table ({TABLE_ID}) found: is this the page at {PAGE}?")
    missing = [name for name in REQUIRED if name not in table.headings]
    if missing:
        raise ValueError(f"The notice table on {PAGE} lacks column(s): {', '.join(missing)}")
    unknown = sorted(set(table.headings) - set(COLUMNS))
    if unknown:
        log.warning("Unrecognised Virginia table column(s), ignored: %s", ", ".join(unknown))
    rows: list[dict[str, Any]] = []
    for cells in table.records:
        record = {
            COLUMNS[name]: lines
            for name, lines in zip(table.headings, cells, strict=False)
            if COLUMNS.get(name)
        }
        # The first line of the cell is the name; the rest is the address.
        name, *address = [line.strip(" ,") for line in record.get("company", [])] or [""]
        notice_date = _date(" ".join(record.get("notice_date", [])))
        if not name or not notice_date:
            continue
        effective = _date(" ".join(record.get("effective_date", [])))
        rows.append(
            {
                "state": STATE,
                "county": "",
                "notice_date": notice_date,
                "processed_date": None,
                "effective_date": None if effective in placeholder else effective,
                "company": name,
                "layoff_closure": ", ".join(filter(None, record.get("layoff_closure", []))),
                "employees": _int(" ".join(record.get("employees", []))),
                "address": ", ".join(filter(None, address)),
                "industry": None,
                "city": _city(" ".join(record.get("city", []))),
                "region": None,
                # One filing lists a record per worksite: the filing is the
                # company and the notice date. A rescinded notice is retitled.
                "notice_ref": f"{_RESCINDED.sub('', name) or name} | {notice_date}",
            }
        )
    return rows


def load(
    url: str | None = None, file: str | Path | None = None
) -> tuple[list[dict[str, Any]], str]:
    """The page's rows and where they came from (a saved HTML file, or the page's URL)."""
    if file:
        return parse(Path(file).read_text(encoding="utf-8")), str(file)
    origin = url or PAGE
    res = httpx.get(
        origin,
        headers={"User-Agent": fetch.USER_AGENT, "Accept": "text/html"},
        timeout=fetch.TIMEOUT,
        follow_redirects=True,
    )
    res.raise_for_status()
    return parse(res.text, dt.datetime.now(dt.UTC).date()), origin
