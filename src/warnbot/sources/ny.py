"""New York: the Department of Labor's WARN dashboard, read through its CSV export.

This source is an exception to the project's rule that sources are read from
government-hosted sites only. NY DOL stopped posting notices on its own site
on 2025-04-01 and has published them since only through a Tableau Public
dashboard, which dol.ny.gov/warn-dashboard embeds. The owner allowed this one
exception on 2026-12-11 because the dashboard is the agency's own channel.
The exception covers this workbook and nothing else on Tableau. If Tableau
refuses warnBot's requests (a 403, a challenge, a login wall), drop the
source; do not work around the refusal.

The export is the "WARN List" view's plain .csv, a few hundred kilobytes with
every notice the dashboard holds (from 2025 on, plus a few older ones), read
whole each run. It has one record per impacted site, so a notice covering
several sites is several rows. An amended notice appears as a further record
with the same business, site and notice date but a later posting date; a
rescinded one has "(Rescission)" added to the business name.

New York reports no city of its own (it is inside the address). The Workforce
Development Area is stored as the region. The reason for the layoff and the
dashboard's row index are read past.
"""

from __future__ import annotations

import csv
import io
import logging
import re
from pathlib import Path
from typing import Any

import httpx

from warnbot import fetch

log = logging.getLogger(__name__)

STATE = "NY"
PAGE = "https://dol.ny.gov/warn-dashboard"
# ":showVizHome=no" is Tableau's documented switch for answering with the view
# itself; without it the address redirects to the profile page, which has no .csv.
EXPORT = (
    "https://public.tableau.com/views/WorkerAdjustmentRetrainingNotificationWARN"
    "/WARNList.csv?:showVizHome=no"
)

# Export column (lower case, single-spaced) -> row field.
COLUMNS = {
    "business legal name": "company",
    "date of warn notice": "notice_date",
    "date posted": "processed_date",
    "date layoff/closure starts": "effective_date",
    "impacted site address": "address",
    "impacted site county": "county",
    "industry": "industry",
    "layoff or closure?": "layoff_closure",
    "permanent or temporary layoff?": "permanence",  # joined onto layoff_closure
    "workforce development area": "region",
    "min. number of affected workers": "employees",
    "number of affected workers": "employees",
}
IGNORED = {"reason for layoff/closure", "index"}
REQUIRED = ("company", "notice_date")
_BLANK = {"", "n/a", "not found", "null"}
_RESCISSION = re.compile(r"\s*\(rescission\)\s*$", re.IGNORECASE)


def _text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value)).strip() if value is not None else ""


def _known(value: Any) -> str:
    """The text, or '' for the dashboard's placeholders ('n/a', 'Not Found')."""
    text = _text(value)
    return "" if text.lower() in _BLANK else text


def _date(value: Any) -> str | None:
    """'2026-02-13' and '1/12/2026' -> ISO dates (the export uses both forms)."""
    text = _text(value)
    if match := re.match(r"(\d{4})-(\d{2})-(\d{2})", text):
        return match.group(0)
    if match := re.match(r"(\d{1,2})/(\d{1,2})/(\d{4})$", text):
        month, day, year = match.groups()
        return f"{year}-{int(month):02d}-{int(day):02d}"
    return None


def _int(value: Any) -> int | None:
    try:
        return int(float(str(value).replace(",", "")))
    except TypeError, ValueError:
        return None


def _county(value: Any) -> str:
    """'Kings' -> 'Kings County', the form California's report uses."""
    name = _known(value)
    return f"{name} County" if name and not name.lower().endswith("county") else name


def _region(value: Any) -> str | None:
    """The Workforce Development Area, unless the cell holds someone's contact details.

    The field is typed by hand; one record has an official's office address
    and email in it, which must not reach the public state branch.
    """
    region = _known(value)
    if not region or "@" in region or len(region) > 80 or re.search(r"\d{3}", region):
        return None
    return region


def parse(text: str) -> list[dict[str, Any]]:
    """Rows from the export's CSV text; records without a business or notice date are skipped."""
    table = list(csv.reader(io.StringIO(text.lstrip("﻿"))))
    header = [_text(cell).lower() for cell in table[0]] if table else []
    fields = [COLUMNS.get(name) for name in header]
    missing = [name for name in REQUIRED if name not in fields]
    if missing:
        raise ValueError(
            f"Not the New York WARN export: no column for {', '.join(missing)} "
            f"(first line: {text[:80].splitlines()[0] if text.strip() else ''!r})"
        )
    unknown = sorted({n for n, f in zip(header, fields, strict=True) if not f} - IGNORED - {""})
    if unknown:
        log.warning("Unrecognised New York export column(s), ignored: %s", ", ".join(unknown))
    rows: list[dict[str, Any]] = []
    for cells in table[1:]:
        record: dict[str, str] = {}
        for field, cell in zip(fields, cells, strict=False):
            if field and field not in record:  # the county view repeats the worker count
                record[field] = cell
        company = _text(record.get("company"))
        notice_date = _date(record.get("notice_date"))
        if not company or not notice_date:
            continue
        kind = (_known(record.get("layoff_closure")), _known(record.get("permanence")))
        rows.append(
            {
                "state": STATE,
                "county": _county(record.get("county")),
                "notice_date": notice_date,
                "processed_date": _date(record.get("processed_date")),
                "effective_date": _date(record.get("effective_date")),
                "company": company,
                "layoff_closure": " ".join(part for part in kind if part),
                "employees": _int(record.get("employees")),
                "address": _text(record.get("address")),
                "industry": _known(record.get("industry")) or None,
                "city": None,
                "region": _region(record.get("region")),
                # One filing lists a row per worksite, and a rescission
                # renames the business: all of them are one notice.
                "notice_ref": f"{_RESCISSION.sub('', company)} | {notice_date}",
            }
        )
    return rows


def load(
    url: str | None = None, file: str | Path | None = None
) -> tuple[list[dict[str, Any]], str]:
    """The export's rows and where they came from (a CSV file, or the export's URL)."""
    if file:
        return parse(Path(file).read_text(encoding="utf-8-sig")), str(file)
    origin = url or EXPORT
    res = httpx.get(
        origin,
        headers={"User-Agent": fetch.USER_AGENT, "Accept": "text/csv"},
        timeout=fetch.TIMEOUT,
        follow_redirects=True,
    )
    res.raise_for_status()
    return parse(res.content.decode("utf-8-sig")), origin
