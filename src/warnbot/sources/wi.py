"""Wisconsin: the Department of Workforce Development's layoff notices.

DWD lists the plant closing and mass layoff notices filed with it on
dwd.wisconsin.gov: the current year on "Layoff Notices and Updates Filed
with DWD", and each earlier year on a page of its own (.../2025). A run
reads the current page and last year's: two requests. Last year's page may
be missing (404) and is then passed over.

The site's robots.txt allows these pages to ordinary bots; it shuts out the
crawlers that collect for AI training by name and signals "ai-train=no".
warnBot only records and republishes the notices. Should the stored notices
ever be used to train a model, Wisconsin's are to be left out.

A page has one "New Notices" table a month, newest month first, and each
record is one site of one filing:

    Company                      the name, linked to the notice itself (a PDF)
    City                         also "Multiple", "Statewide-Remote Employees"
    Affected Workers (Change)    "196"; on an update "71 (+2)": the new total
                                 and the change, of which the total is kept
    Notice Received              the notice date, and the processed date
    Original Notice Type /       "CL" (facility closure) or "WR" (workforce
      Update Type                reduction); on an update what changed: "AW",
                                 "LS", "OC", "RN". Stored spelled out
    Layoff Begin Date
    NAICS Description            the industry, in words
    County
    Workforce Development Area   stored as the region

"Unknown", "TBD" and "Multiple" are left empty; a city that is not one place
is kept as typed in the address. Under some company names is a note from
the department in italics, which is left out. The second table of a month,
"Updates to Previously Filed Notices", only points back to the month of the
original and is not read.

The notice PDFs are named by the day they were received and a serial
(2026030301.pdf), the same number the site used before its addresses
changed; that number is the notice_ref. A notice for two sites is two
records linking to one file, and so one notice. An update is a record of
its own right under its original, in the original's month, named
"UPDATE 1 - Company" (once "Company - Revision 1"), with its own file and
received date. It is stored as a further row of the original's notice:
the company without the label, the original's number as the notice_ref,
and "Update 1: ..." as its type. The original is the record above with
the same name, spacing and punctuation aside ("UnityPoint Health" is updated
as "Unity Point Health"). An update whose original is not above it in the
same table (none when this was written) keeps its own number.

An update repeats the notice's whole number of workers, not the change, so
the rows of a notice must not be added up blindly. The received date is
also stored as the processed date, which puts an update after its original
where the latest record of a site is wanted. The department sometimes
leaves the original's received date on an update. An update listed under a
notice of an earlier year than last is not seen: its page is not read.

The PDFs are never read and their addresses are not stored: they carry the
names and phone numbers of the employer's contacts.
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

import httpx

from warnbot import fetch

log = logging.getLogger(__name__)

STATE = "WI"
PAGE = "https://dwd.wisconsin.gov/dislocatedworker/layoff-notices"
EARLIER = PAGE + "/{year}"
DELAY = 1  # seconds between the two requests; robots.txt sets no crawl delay

# Table heading (lower case) -> what it holds.
COLUMNS = {
    "company": "company",
    "city": "city",
    "affected workers (change)": "employees",
    "notice received": "notice_date",
    "original notice type / update type": "type",
    "layoff begin date": "effective_date",
    "naics description": "industry",
    "county": "county",
    "workforce development area": "region",
}
REQUIRED = ("company", "notice received")
KEY_HEADING = "notice received"  # what tells a table of notices from one of pointers

# The page's legend.
TYPES = {
    "CL": "Facility Closure",
    "WR": "Workforce Reduction",
    "AW": "Change to Number of Affected Workers",
    "LS": "Change to Layoff Schedule",
    "OC": "Other Change",
    "RN": "Rescission of Notice",
}

_BLANK = {"", "unknown", "multiple", "tbd", "n/a"}
_DATE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")
_FILE = re.compile(r"/(\d{10})\.pdf(?:[?#]|$)", re.IGNORECASE)
_UPDATE = re.compile(r"^update\s*(\d*)\s*[-:]\s*(.+)$", re.IGNORECASE)
_REVISION = re.compile(r"^(.+?)\s*[-:]\s*revision\s*(\d*)$", re.IGNORECASE)
_NOT_A_CITY = re.compile(r"\b(?:statewide|remote|various|multiple)\b", re.IGNORECASE)


def _text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value)).strip() if value is not None else ""


def _known(value: Any) -> str:
    text = _text(value)
    return "" if text.lower() in _BLANK else text


def _date(value: str) -> str | None:
    """The first 'M/D/YYYY' in the text, as an ISO date."""
    match = _DATE.search(value)
    if not match:
        return None
    month, day, year = (int(part) for part in match.groups())
    try:
        return dt.date(year, month, day).isoformat()
    except ValueError:
        return None


def _int(value: str) -> int | None:
    """'196' and '71 (+2)' -> 196 and 71; 'TBD (0)' -> None."""
    match = re.match(r"\s*(\d[\d,]*)", value)
    return int(match.group(1).replace(",", "")) if match else None


def _type(value: str) -> str:
    """'LS, AW' -> 'Change to Layoff Schedule, Change to Number of Affected Workers'."""
    codes = [code for code in re.split(r"[,/;\s]+", _known(value)) if code]
    return ", ".join(TYPES.get(code.upper(), code) for code in codes)


def _label(name: str) -> tuple[str, str | None]:
    """('Henkel', '1') from 'UPDATE 1 - Henkel'; (name, None) for an original."""
    match = _UPDATE.match(name)
    if match:
        return match.group(2).strip(), match.group(1)
    match = _REVISION.match(name)
    if match:
        return match.group(1).strip(), match.group(2)
    return name, None


@dataclass
class _Cell:
    parts: list[str] = field(default_factory=list)
    lead: str | None = None  # the text above the first line break
    href: str = ""  # the first link that leads somewhere

    @property
    def text(self) -> str:
        return _text("".join(self.parts))


class _Tables(HTMLParser):
    """Every table's lines, each cell with its text and its first link.

    sources/_table.py reads one table as text; here a page has a table a
    month, the notice number is in a link, and a note shares the company's cell.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tables: list[list[list[_Cell]]] = []
        self._depth = 0
        self._row: list[_Cell] | None = None
        self._cell: _Cell | None = None

    def _close_cell(self) -> None:
        if self._cell is not None and self._row is not None:
            self._row.append(self._cell)
        self._cell = None

    def _close_row(self) -> None:
        self._close_cell()
        if self._row and self.tables:
            self.tables[-1].append(self._row)
        self._row = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "table":
            self._depth += 1
            if self._depth == 1:
                self.tables.append([])
        elif self._depth != 1:
            return
        elif tag == "tr":
            self._close_row()
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._close_cell()
            self._cell = _Cell()
        elif self._cell is not None and tag == "br":
            if self._cell.lead is None:
                self._cell.lead = self._cell.text
            self._cell.parts.append(" ")
        elif self._cell is not None and tag == "a" and not self._cell.href:
            self._cell.href = dict(attrs).get("href") or ""

    def handle_endtag(self, tag: str) -> None:
        if tag == "table" and self._depth:
            if self._depth == 1:
                self._close_row()
            self._depth -= 1
        elif self._depth != 1:
            return
        elif tag in ("td", "th"):
            self._close_cell()
        elif tag == "tr":
            self._close_row()

    def handle_data(self, data: str) -> None:
        if self._depth == 1 and self._cell is not None:
            self._cell.parts.append(data)


def _place(value: str) -> tuple[str | None, str]:
    """(city, address): 'Statewide-Remote Employees' is no city and is kept in the address."""
    if value.lower() == "multiple" or not _known(value):
        return None, ""
    if _NOT_A_CITY.search(value):
        return None, value
    return value, ""


def _county(value: str) -> str:
    county = _known(value)
    return f"{county} County" if county and not county.lower().endswith("county") else county


def parse(html: str) -> list[dict[str, Any]]:
    """Rows from one year's page; records without a company or a received date are skipped."""
    parser = _Tables()
    parser.feed(html)
    parser.close()
    found = False
    rows: list[dict[str, Any]] = []
    for table in parser.tables:
        # Company, letters and digits only -> its notice's number. An update is
        # in its original's table; elsewhere the name may be another notice's.
        originals: dict[str, str] = {}
        if not table:
            continue
        headings = [cell.text.lower() for cell in table[0]]
        if KEY_HEADING not in headings:
            continue  # the pointers to updated notices, or some other table
        found = True
        missing = [name for name in REQUIRED if name not in headings]
        if missing:
            raise ValueError(f"Wisconsin's notice table lacks column(s): {', '.join(missing)}")
        unknown = sorted({name for name in headings if name} - set(COLUMNS))
        if unknown:
            log.warning("Unrecognised Wisconsin column(s), ignored: %s", ", ".join(unknown))
        for cells in table[1:]:
            record = {COLUMNS[n]: c for n, c in zip(headings, cells, strict=False) if n in COLUMNS}
            first = record["company"]
            name = first.text if first.lead is None else first.lead  # without the note
            company, update = _label(name)
            received = record["notice_date"].text
            notice_date = _date(received)
            if not company or not notice_date:
                continue

            def cell(key: str, record: dict[str, _Cell] = record) -> str:
                return record[key].text if key in record else ""

            number = _FILE.search(first.href)
            ref = number.group(1) if number else f"{company} | {notice_date}"
            kind = _type(cell("type"))
            # "UnityPoint Health" is updated as "Unity Point Health".
            filer = re.sub(r"[\W_]+", "", company.lower())
            if update is None:
                originals[filer] = ref
            else:
                if filer not in originals:
                    log.warning("Wisconsin update without its original on the page: %s", name)
                ref = originals.get(filer, ref)
                kind = f"Update {update}: {kind}".replace(" :", ":").strip(" :")
            city, address = _place(cell("city"))
            rows.append(
                {
                    "state": STATE,
                    "county": _county(cell("county")),
                    "notice_date": notice_date,
                    # The one date published; it puts an update after its original.
                    "processed_date": notice_date,
                    "effective_date": _date(cell("effective_date")),
                    "company": company,
                    "layoff_closure": kind,
                    "employees": _int(cell("employees")),
                    "address": address,
                    "industry": _known(cell("industry")) or None,
                    "city": city,
                    "region": _known(cell("region")) or None,
                    # The number of the notice's file; an update carries its original's.
                    "notice_ref": ref,
                }
            )
    if not found:
        raise ValueError(f"No table with a {KEY_HEADING!r} column")
    return rows


def load(
    url: str | None = None, file: str | Path | None = None
) -> tuple[list[dict[str, Any]], str]:
    """The notices' rows and where they came from (a saved page, or the current page's URL)."""
    if file:
        return parse(Path(file).read_text(encoding="utf-8")), str(file)
    origin = url or PAGE
    headers = {"User-Agent": fetch.USER_AGENT, "Accept": "text/html"}
    with httpx.Client(headers=headers, timeout=fetch.TIMEOUT, follow_redirects=True) as http:
        res = http.get(origin)
        res.raise_for_status()
        rows = parse(res.text)
        if not url:
            time.sleep(DELAY)
            year = dt.datetime.now(dt.UTC).year - 1
            res = http.get(EARLIER.format(year=year))
            if res.status_code == 404:
                log.info("Wisconsin has no layoff notices page for %d", year)
            else:
                res.raise_for_status()
                rows.extend(parse(res.text))
    return rows, origin
