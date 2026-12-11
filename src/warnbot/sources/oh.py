"""Ohio: the Department of Job and Family Services' list of current WARN notices.

The list is a table on jfs.ohio.gov, which answers automated requests with
404 (even its home page), so the page itself is never read. The table is
drawn from a CSV on the state's file host, dam.assets.ohio.gov, which does
answer; the owner read its address out of the page on 2026-12-11. The file
holds the current year only, and its name carries the year, so the address
is built from the date: in January, before the new year's file exists, the
previous year's is read instead. Check the address against the page if both
are missing.

Above the header the file has two lines of table settings. Each record is
one notice: the company, the date the state received it, "City/County",
layoff or closure, the number affected and the layoff date. An amended
notice takes the place of the original's line: its company gains "UPDATE"
(or "UPDATE 2") in front and the line has its own received date, so it is
recorded as a further notice beside the original already in the state.

The file also has the employer's phone number, whether a union is involved
and a link to the notice itself (a PDF). None of the three is stored; the
phone number is a contact detail and must stay out of the public state.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import logging
import re
from pathlib import Path
from typing import Any

import httpx

from warnbot import fetch

log = logging.getLogger(__name__)

STATE = "OH"
PAGE = (
    "https://jfs.ohio.gov/job-workforce-services/job-programs-and-services/"
    "submit-a-warn-notice/current-public-notices-of-layoffs-and-closures"
)
FILE = (
    "https://dam.assets.ohio.gov/raw/upload/jfs.ohio.gov/warn/WARN%20{year}/{year}-warn-notice.csv"
)

# File column (lower case) -> row field; None for columns read past.
COLUMNS: dict[str, str | None] = {
    "company": "company",
    "date received": "notice_date",
    "city/county": "place",
    "layoff/closure": "layoff_closure",
    "potential number affected": "employees",
    "layoff date": "effective_date",
    "url": None,
    "phone number": None,
    "union": None,
}
REQUIRED = ("company", "date received")
_BLANK = {"", "unknown", "n/a", "tbd"}
_DATE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")
_UPDATE = re.compile(r"^update(?:\s+\d+)?\s+", re.IGNORECASE)


def _text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value)).strip() if value is not None else ""


def _known(value: Any) -> str:
    text = _text(value)
    return "" if text.lower() in _BLANK else text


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


def _place(value: Any) -> tuple[str | None, str]:
    """'Tiffin/Seneca' -> ('Tiffin', 'Seneca County'); unknown parts are left out."""
    city, _, county = _text(value).partition("/")
    city, county = _known(city), _known(county)
    if county and not county.lower().endswith("county"):
        county = f"{county} County"
    return city or None, county


def parse(text: str) -> list[dict[str, Any]]:
    """Rows from the file's text; records without a company or a received date are skipped."""
    records = list(csv.reader(io.StringIO(text.lstrip("﻿"))))
    start = next((i for i, r in enumerate(records) if r and _text(r[0]).lower() == "company"), None)
    if start is None:
        raise ValueError("No header row starting with 'Company' in the Ohio WARN file")
    names = [_text(name).lower() for name in records[start]]
    missing = [name for name in REQUIRED if name not in names]
    if missing:
        raise ValueError(f"The Ohio WARN file no longer has column(s): {', '.join(missing)}")
    unknown = sorted({name for name in names if name} - set(COLUMNS))
    if unknown:
        log.warning("Unrecognised Ohio file column(s), ignored: %s", ", ".join(unknown))

    rows: list[dict[str, Any]] = []
    for cells in records[start + 1 :]:
        record = {COLUMNS.get(n): c for n, c in zip(names, cells, strict=False) if COLUMNS.get(n)}
        company = _text(record.get("company"))
        notice_date = _date(record.get("notice_date"))
        if not company or not notice_date:
            continue
        city, county = _place(record.get("place"))
        rows.append(
            {
                "state": STATE,
                "county": county,
                "notice_date": notice_date,
                "processed_date": None,
                "effective_date": _date(record.get("effective_date")),
                "company": company,
                "layoff_closure": _known(record.get("layoff_closure")),
                "employees": _int(record.get("employees")),
                "address": "",
                "industry": None,
                "city": city,
                "region": None,
                # A record is a notice. An update is listed under its own
                # received date, so only the "UPDATE" label is left out.
                "notice_ref": f"{_UPDATE.sub('', company)} | {notice_date}",
            }
        )
    return rows


def load(
    url: str | None = None, file: str | Path | None = None
) -> tuple[list[dict[str, Any]], str]:
    """The file's rows and where they came from (a saved CSV, or the file's URL)."""
    if file:
        return parse(Path(file).read_text(encoding="utf-8-sig")), str(file)
    year = dt.datetime.now(dt.UTC).year
    candidates = [url] if url else [FILE.format(year=year), FILE.format(year=year - 1)]
    headers = {"User-Agent": fetch.USER_AGENT, "Accept": "text/csv"}
    with httpx.Client(headers=headers, timeout=fetch.TIMEOUT, follow_redirects=True) as http:
        for origin in candidates:
            res = http.get(origin)
            if res.status_code == 404 and origin is not candidates[-1]:
                log.warning("No Ohio WARN file at %s yet; trying the year before", origin)
                continue
            res.raise_for_status()
            return parse(res.content.decode("utf-8-sig")), origin
    raise AssertionError("unreachable")  # the last candidate returns or raises
