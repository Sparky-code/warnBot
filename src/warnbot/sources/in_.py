"""Indiana: the Department of Workforce Development's list of WARN notices.

The department lists every notice it has received since mid-2008 in one
table on in.gov, "Current WARN Notices", newest first. The whole table is in
the page as plain HTML (the browser only sorts and pages it), so a run is
one request of about 800 kB; there is no way to ask for less. A run keeps
the notices dated from 1 January of the year before, as the other states'
sources do, and leaves the older ones for a later backfill. in.gov's
robots.txt disallows nothing. (The module is `in_` because `in` is a Python
keyword.)

The table is typed by hand, and each record is one worksite of a notice:

    Company                        the company, sometimes with a label after
                                   it: "Revised (3/27/25)", "-Revised",
                                   "-Attachment", "Additional Documents (...)"
    City                           usually one city; also a list of them,
                                   "Statewide", "Out-of-State" or a city in
                                   another state; kept as typed
    Affected Workers               "99"; "5 in Indiana" and "4 Hoosiers" are
                                   read; "100+", "40-50", "All" and the like
                                   are None
    Notice Date
    LO/CL Date                     the layoff or closure date: one date, a
                                   range or words ("Q1 2019"); the first full
                                   date is kept
    NAICS                          a code of two to eight digits, or a sector
                                   range such as "31-33"
    Description of Work/Industry   stored as the industry with the code:
                                   "Billing Services (NAICS 541219-01)"
    Notice Type                    "CL", "LO", "TR" or "RH", written out from
                                   the page's legend (Closure, Layoff,
                                   Transfer, Reduction in Hours); anything
                                   else ("Potential Closure") is kept as typed
    (a link to the notice itself, a PDF; not read or stored)

Until 2021 a revised notice, or a further document of one, was listed as a
line of its own under the original: the company with its label, and "N/A" in
every other column, the notice date included. Such a line only carries the
link to the document and is skipped, as is any line without a notice date.
Since then a revision is marked on the original's line instead ("US Arconic
LLC Revised (3/27/25)") and the line keeps its notice date; three notices of
2020 are marked "Additional Documents (...)" the same way.

Indiana issues no notice number, so the notice is the company and the
notice date, as for New York and Ohio: a company's two worksites filed on
one day are two rows of one notice. Such a label is left out of the company
and so of the notice_ref, so marking a line as revised makes neither a
second notice nor a second row; a number or date changed with it becomes a
further row of the same notice.

Some cells hold the remains of broken markup ("Valparaiso/td>",
"Cambridgebr />City", "Rehabilitation/u>"), which are cleaned off. Dates are stored as typed,
slips included (one 2026 notice gives a closure date in 2020). There is no
county, address or region, and the table holds no contact details; the
linked PDFs do, and are never fetched.
"""

from __future__ import annotations

import datetime as dt
import logging
import re
from pathlib import Path
from typing import Any

import httpx

from warnbot import fetch
from warnbot.sources import _table

log = logging.getLogger(__name__)

STATE = "IN"
HISTORY_YEARS = 1  # whole years kept before the current one
PAGE = "https://www.in.gov/dwd/warn-notices/current-warn-notices/"

# Table heading (lower case) -> what it holds.
COLUMNS = {
    "company": "company",
    "city": "city",
    "affected workers": "employees",
    "notice date": "notice_date",
    "lo/cl date": "effective_date",
    "naics": "naics",
    "description of work/industry": "industry",
    "notice type": "type",
}
REQUIRED = ("company", "notice date")
# The page's legend.
TYPES = {
    "cl": "Closure",
    "lo": "Layoff",
    "l/o": "Layoff",
    "tr": "Transfer",
    "rh": "Reduction in Hours",
}
_BLANK = {"", "n/a", "unknown", "tbd"}

_DATE = re.compile(r"(?<![\d/])(\d{1,2})/(\d{1,2})/(\d{4}|\d{2})(?!\d)")
_COUNT = re.compile(r"(\d[\d,]*)(?: in Indiana| Hoosiers)?", re.IGNORECASE)
_BROKEN_TAG = re.compile(r"(?:/(?:td|u)|br\s*/)>")
_LABEL = re.compile(
    r"[\s-]*\b(?:Revised|Additional Documents)\b(?:\s*\([^()]*\))?\s*$", re.IGNORECASE
)


def _clean(value: str) -> str:
    """The cell without the remains of broken markup: 'Valparaiso/td>' -> 'Valparaiso'."""
    return _table.text(_BROKEN_TAG.sub(" ", value))


def _known(value: str) -> str:
    return "" if value.lower() in _BLANK else value


def _date(value: str) -> str | None:
    """The first full 'M/D/YYYY' or 'M/D/YY' in the text, as an ISO date."""
    for match in _DATE.finditer(value):
        month, day, year = (int(part) for part in match.groups())
        try:
            return dt.date(year + 2000 if year < 100 else year, month, day).isoformat()
        except ValueError:
            continue
    return None


def _int(value: str) -> int | None:
    """'99', '1,200' and '5 in Indiana' -> 99, 1200 and 5; '100+' and '40-50' -> None."""
    match = _COUNT.fullmatch(value)
    return int(match.group(1).replace(",", "")) if match else None


def _industry(description: str, naics: str) -> str | None:
    """'Billing Services' and '541219-01' -> 'Billing Services (NAICS 541219-01)'."""
    if description and naics:
        return f"{description} (NAICS {naics})"
    return description or (f"NAICS {naics}" if naics else None)


def parse(html: str) -> list[dict[str, Any]]:
    """Rows from the page; records without a company or a notice date are skipped."""
    headings, records = _table.read(html, "notice date")
    missing = [name for name in REQUIRED if name not in headings]
    if missing:
        raise ValueError(f"Indiana's WARN table lacks column(s): {', '.join(missing)}")
    unknown = sorted({name for name in headings if name} - set(COLUMNS))
    if unknown:
        log.warning("Unrecognised Indiana column(s), ignored: %s", ", ".join(unknown))
    rows: list[dict[str, Any]] = []
    for cells in records:
        record = {
            COLUMNS[n]: _clean(c) for n, c in zip(headings, cells, strict=False) if n in COLUMNS
        }
        # A revision is marked on the line of the notice it revises.
        company = _LABEL.sub("", record.get("company", "")).strip()
        notice_date = _date(record.get("notice_date", ""))
        if not company or not notice_date:
            continue
        kind = _known(record.get("type", ""))
        rows.append(
            {
                "state": STATE,
                "county": "",
                "notice_date": notice_date,
                "processed_date": None,
                "effective_date": _date(record.get("effective_date", "")),
                "company": company,
                "layoff_closure": TYPES.get(kind.lower(), kind),
                "employees": _int(record.get("employees", "")),
                "address": "",
                "industry": _industry(
                    _known(record.get("industry", "")), _known(record.get("naics", ""))
                ),
                "city": _known(record.get("city", "")) or None,
                "region": None,
                # No notice number is published: a filing is the company and the date.
                "notice_ref": f"{company} | {notice_date}",
            }
        )
    return rows


def _since() -> dt.date:
    """1 January of the year before the current one."""
    return dt.date(dt.datetime.now(dt.UTC).year - HISTORY_YEARS, 1, 1)


def load(
    url: str | None = None, file: str | Path | None = None
) -> tuple[list[dict[str, Any]], str]:
    """The list's rows and where they came from (a saved page, or the page's URL)."""
    if file:
        return parse(Path(file).read_text(encoding="utf-8")), str(file)
    origin = url or PAGE
    headers = {"User-Agent": fetch.USER_AGENT, "Accept": "text/html"}
    with httpx.Client(headers=headers, timeout=fetch.TIMEOUT, follow_redirects=True) as http:
        res = http.get(origin)
        res.raise_for_status()
    floor = _since().isoformat()
    return [row for row in parse(res.text) if row["notice_date"] >= floor], origin
