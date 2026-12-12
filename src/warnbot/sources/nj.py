"""New Jersey: the Department of Labor and Workforce Development's WARN notice archive.

The department's WARN page on nj.gov links one workbook, "2004-2026 WARN
Notice Archive (in Excel)", beside a PDF of each year. The workbook has a
sheet per year ("2026 WARN Notices", newest first) and is read whole each
run: one request, about 200 kB, every notice since 2004. nj.gov sits behind
a web application firewall that answers warnBot's own user agent; if it ever
answers with a challenge page instead of the workbook, the load fails. Do
not work around that.

Each sheet has five columns: Company, City, Month Posted, Effective Date and
Workforce Affected. A row is one worksite of one notice.

New Jersey does not publish the day a notice was filed, only the month it
was posted in. The notice date here is therefore the FIRST DAY OF THAT MONTH
in the sheet's year, a placeholder and not a date the agency reported
(`date_precision` says "month"). There is no county, address, industry or
layoff type either, and no notice ID, so a filing is taken to be the company
and the month, as for Pennsylvania: `notice_ref` leaves out the city, the
effective date and the number affected, so a row the department corrects in
place stays with the notice it belongs to. Two notices one company files in
the same month are therefore one notice here. The sheets do not mark
amendments.

The sheets are typed by hand, so values are read cautiously:

- "City" is kept as typed. It is usually a municipality, sometimes a list of
  them, a list of counties or a remark ("Atlanta, GA (work location: Newark
  International Airport)").
- The effective date is a date cell or text such as "4/10/26 - 11/26/26" or
  "3/15/24, 5/24/24/, 6/21/24"; the first full date is kept. A date more
  than five years from the sheet's year (one cell says 3030) is left out.
- The number affected is a number, or text: "*200" (the 2009 sheet stars
  companies whose buyer rehired most employees) and "240 (Passaic), 417
  (Bergen)" (added up) are read; "TBA", "-" and the like are None.
- A row with no month, or one that is not a month, takes the month of the
  rows around it when they agree (the sheets are in month order); otherwise
  it is skipped, as are a sheet's footnote and stray continuation lines.
- The 2023 and 2024 sheets end with rows copied from the next year's sheet
  (January rows after December's). Rows after the months turn back whose
  company, city and month are also in the next year's sheet are skipped; one
  such copy differs from the next year's row in its effective date.
- A few rows are in a sheet twice, word for word; they are returned as they
  are and the store keeps one.
"""

from __future__ import annotations

import datetime as dt
import io
import logging
import re
import warnings
from pathlib import Path
from typing import Any

import httpx
from openpyxl import load_workbook

from warnbot import fetch

log = logging.getLogger(__name__)

STATE = "NJ"
PAGE = "https://www.nj.gov/labor/business-services/layoffs-and-closing/file-warn-notice/"
FILE = "https://www.nj.gov/labor/assets/PDFs/WARN/WARN_Notice_Archive.xlsx"

# Sheet column (lower case) -> what it holds.
COLUMNS = {
    "company": "company",
    "city": "city",
    "month posted": "month",
    "effective date": "effective_date",
    "workforce affected": "employees",
}
REQUIRED = ("company", "month posted")
MONTHS = {
    name: number
    for number, name in enumerate(
        (
            "january",
            "february",
            "march",
            "april",
            "may",
            "june",
            "july",
            "august",
            "september",
            "october",
            "november",
            "december",
        ),
        start=1,
    )
}
MAX_YEARS_AWAY = 5  # an effective date further than this from its sheet's year is a typo

_SHEET_YEAR = re.compile(r"\s*((?:19|20)\d{2})\b")
_DATE = re.compile(r"(?<![\d/])(\d{1,2})/(\d{1,2})/(\d{4}|\d{2})(?!\d)")
_COUNT = re.compile(r"\*?\s*(\d[\d,]*)")
_COUNTS_BY_PLACE = re.compile(r"\d[\d,]* \([^()]+\)(?:,? (?:and )?\d[\d,]* \([^()]+\))+")


def _text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value)).strip() if value is not None else ""


def _plausible(day: dt.date, year: int) -> bool:
    return abs(day.year - year) <= MAX_YEARS_AWAY


def _date(value: Any, year: int) -> str | None:
    """A date cell, or the first full 'M/D/YY' or 'M/D/YYYY' in the text, as an ISO date."""
    if isinstance(value, dt.datetime):
        value = value.date()
    if isinstance(value, dt.date):
        return value.isoformat() if _plausible(value, year) else None
    for match in _DATE.finditer(_text(value)):
        month, day, written = (int(part) for part in match.groups())
        try:
            found = dt.date(written + 2000 if written < 100 else written, month, day)
        except ValueError:
            continue
        if _plausible(found, year):
            return found.isoformat()
    return None


def _int(value: Any) -> int | None:
    """98, '102', '*200' and '240 (Passaic), 417 (Bergen)' -> 98, 102, 200 and 657; else None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value.is_integer() else None
    text = _text(value)
    if _COUNTS_BY_PLACE.fullmatch(text):
        return sum(int(n.replace(",", "")) for n in re.findall(r"(\d[\d,]*) \(", text))
    match = _COUNT.fullmatch(text)
    return int(match.group(1).replace(",", "")) if match else None


def _records(sheet: Any) -> list[dict[str, Any]] | None:
    """A sheet's rows as dicts of raw cells, in order; None if it has no header row."""
    names: list[str] | None = None
    records: list[dict[str, Any]] = []
    for cells in sheet.iter_rows(values_only=True):
        if names is None:
            if cells and _text(cells[0]).lower() == "company":
                names = [_text(cell).lower() for cell in cells]
                missing = [name for name in REQUIRED if name not in names]
                if missing:
                    raise ValueError(
                        f"Sheet {sheet.title!r} of the New Jersey WARN archive no longer has"
                        f" column(s): {', '.join(missing)}"
                    )
                unknown = sorted({name for name in names if name} - set(COLUMNS))
                if unknown:
                    log.warning(
                        "Unrecognised New Jersey column(s) in %r, ignored: %s",
                        sheet.title,
                        ", ".join(unknown),
                    )
            continue
        record = {COLUMNS[n]: c for n, c in zip(names, cells, strict=False) if n in COLUMNS}
        if _text(record.get("company")):
            records.append(record)
    return records if names is not None else None


def _months(records: list[dict[str, Any]], title: str) -> list[int | None]:
    """Each record's month number; an unreadable one is taken from its neighbours if they agree."""
    months = [MONTHS.get(_text(r.get("month")).lower()) for r in records]
    for i, month in enumerate(months):
        if month is not None:
            continue
        before = next((m for m in reversed(months[:i]) if m), None)
        after = next((m for m in months[i + 1 :] if m), None)
        typed = _text(records[i].get("month"))
        if before and before == after:
            months[i] = before
        elif typed:  # a footnote has no month at all and is skipped quietly
            log.warning(
                "New Jersey row in %r with month %r skipped: %s",
                title,
                typed,
                _text(records[i].get("company")),
            )
    return months


def _same(record: dict[str, Any]) -> tuple[str, ...]:
    """What tells whether two sheets hold the same row: its company, city and month."""
    return tuple(_text(record.get(field)).lower() for field in ("company", "city", "month"))


def parse(data: bytes) -> list[dict[str, Any]]:
    """Rows from the workbook's bytes, newest sheet first as in the file."""
    if not data.startswith(b"PK"):
        raise ValueError(f"Not a workbook (it starts {data[:40]!r}): is this the file at {FILE}?")
    with warnings.catch_warnings():
        # The sheets' print headers are in a form openpyxl cannot read (harmless).
        warnings.filterwarnings("ignore", "Cannot parse header or footer", UserWarning)
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        sheets: dict[int, tuple[str, list[dict[str, Any]]]] = {}
        for sheet in workbook.worksheets:
            named = _SHEET_YEAR.match(sheet.title)
            records = _records(sheet) if named else None
            if not named or records is None:
                log.warning("New Jersey sheet %r is not a year of notices, skipped", sheet.title)
                continue
            sheets[int(named.group(1))] = (sheet.title, records)
    if not sheets:
        raise ValueError("No sheet of notices named for a year in the New Jersey WARN archive")

    rows: list[dict[str, Any]] = []
    for year, (title, records) in sheets.items():
        next_year = {_same(r) for r in sheets.get(year + 1, ("", []))[1]}
        latest, turned_back, copies = 0, False, 0
        for record, month in zip(records, _months(records, title), strict=True):
            if month is None:
                continue
            turned_back = turned_back or month < latest
            latest = month
            if turned_back and _same(record) in next_year:
                copies += 1
                continue
            company = _text(record["company"])
            notice_date = dt.date(year, month, 1).isoformat()
            rows.append(
                {
                    "state": STATE,
                    "county": "",
                    "notice_date": notice_date,
                    "processed_date": None,
                    "effective_date": _date(record.get("effective_date"), year),
                    "company": company,
                    "layoff_closure": "",
                    "employees": _int(record.get("employees")),
                    "address": "",
                    "industry": None,
                    "city": _text(record.get("city")) or None,
                    "region": None,
                    # The state publishes the month only; the day is a placeholder.
                    "date_precision": "month",
                    # No notice ID is published: a filing is the company and the month.
                    "notice_ref": f"{company} | {notice_date[:7]}",
                }
            )
        if copies:
            log.info(
                "New Jersey sheet %r: %d row(s) copied from %d skipped", title, copies, year + 1
            )
    return rows


def load(
    url: str | None = None, file: str | Path | None = None
) -> tuple[list[dict[str, Any]], str]:
    """The archive's rows and where they came from (a saved workbook, or the file's URL)."""
    if file:
        return parse(Path(file).read_bytes()), str(file)
    origin = url or FILE
    res = httpx.get(
        origin,
        headers={"User-Agent": fetch.USER_AGENT},
        timeout=fetch.TIMEOUT,
        follow_redirects=True,
    )
    res.raise_for_status()
    return parse(res.content), origin
