"""Illinois: the Department of Commerce and Economic Opportunity's WARN search.

DCEO's own WARN page (dceo.illinois.gov/workforcedevelopment/warn.html)
sends readers to Illinois workNet, the state's workforce portal, for "WARN
reporting". The page there (PAGE) embeds the public WARN dashboard of IEBS,
the Illinois Employment Business System, on apps.illinoisworknet.com. The
dashboard is an app with no file behind it: it fills its table by posting a
search to its own public endpoint (SEARCH), which answers automated requests
with JSON and needs no login or token. The list goes back to 1987 (about
4,900 records, 10 MB), so a run does not read all of it: it posts the
dashboard's own search with one filter, the last report date, set to
1 January of the year before, and reads those records 1,000 at a time
(about 250 records and one request of 0.5 MB when this was written). A
record from before then that the agency updates comes back into the window
with its ID and its first report date. `search(origin, since=None)` reads
the whole list. The same portal also has monthly reports (workbooks, older
ones PDFs); they come out once a month and are not read.

A record is one layoff event at one site and carries the agency's own
"IEBS ID" (such as 20261104004), which is the notice_ref here. A filing that
covers three sites is three records with three IDs, so it is three notices;
New York and Florida, which issue no ID, are grouped by company and date
instead. An amended or supplemental notice does not get a record of its
own: the agency updates the record in place (its last report date and its
counts change, the ID and the initial report date stay), so under the ID it
stays one notice.

Each record lists its scheduled layoffs, each a date and a number of
workers, and the dashboard shows their sum as the number affected. Each
scheduled layoff is one row here, so a notice's rows add up to the agency's
figure and a supplemental notice that schedules a further layoff adds a row.
A record with no scheduled layoffs (mostly older ones) is one row with the
expected layoff date and the count the record itself gives. If the agency
changes a layoff already scheduled, the changed one is recorded as a further
row beside the old one, as rows are never deleted.

The notice date is the initial report date, the day of the first notice.
Illinois reports no county in the list; the Local Workforce Innovation Area
is stored as the region ("LWIA 7"). A few sites are outside Illinois (the
address says where). Records the agency marks as having no WARN notice are
skipped.

Each record also names the Rapid Response staff member handling it. That is
a personal detail and is never stored, nor are coordinates, causes, Trade
Act details or the case status.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import re
import time
from pathlib import Path
from typing import Any

import httpx

from warnbot import fetch

log = logging.getLogger(__name__)

STATE = "IL"
PAGE = "https://www.illinoisworknet.com/LayoffRecovery/Pages/IllinoisWARNData.aspx"
SEARCH = "https://apps.illinoisworknet.com/iebs/api/public/searchWarn"
PAGE_SIZE = 1000
MAX_PAGES = 50  # ten times the list's size; reaching it means the paging went wrong
PAUSE = 2.0  # seconds between pages
HISTORY_YEARS = 1  # whole years read before the current one, by last report date

# The dashboard's own search; a run sets only the start of the last report date. Sorting by the IEBS
# ID keeps the pages stable: a record added during a run lands on the last one.
QUERY: dict[str, Any] = {
    "search": "",
    "statuses": [],
    "lastDateReportedStart": None,
    "lastDateReportedEnd": None,
    "column": "IebsId",
    "columnSort": 1,
    "direction": "1",
}

REQUIRED = ("IebsId", "LocationName", "InitialReportDate")


def _text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value)).strip() if value is not None else ""


def _date(value: Any) -> str | None:
    """'2026-12-08T00:00:00' -> '2026-12-08'."""
    match = re.match(r"\d{4}-\d{2}-\d{2}", str(value or ""))
    return match.group(0) if match else None


def _count(value: Any) -> int | None:
    """A number of workers; None for a missing one and for 0, which the agency uses for unknown."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return int(value) or None


def _region(value: Any) -> str | None:
    """7 -> 'LWIA 7'; sites outside Illinois have no area (0 or nothing)."""
    number = _count(value)
    return f"LWIA {number}" if number else None


def _layoffs(record: dict[str, Any]) -> list[tuple[str | None, int | None]]:
    """A record's scheduled layoffs as (date, workers), earliest first.

    Without any, the record's own expected date and count stand in.
    """
    events = record.get("ScheduledEvents")
    found = sorted(
        (
            (_date(event.get("LayoffDate")), _count(event.get("LayoffCount")))
            for event in (events if isinstance(events, list) else [])
            if isinstance(event, dict)
        ),
        key=lambda pair: (pair[0] or "", pair[1] or 0),
    )
    if found:
        return found
    workers = _count(record.get("RevisedCount")) or _count(record.get("LayoffCount"))
    return [(_date(record.get("ExpectedLayoff")), workers)]


def records(payload: Any) -> list[dict[str, Any]]:
    """The records in one answer of the search: {"Total": n, "Layoffs": [...]}."""
    layoffs = payload.get("Layoffs") if isinstance(payload, dict) else None
    if not isinstance(layoffs, list):
        raise ValueError(f"Not an answer from the Illinois WARN search at {SEARCH}: no 'Layoffs'")
    return [record for record in layoffs if isinstance(record, dict)]


def parse(found: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Rows from the search's records, one per scheduled layoff.

    Records without an ID, a name or a report date are skipped, and so are
    those the agency marks as having no WARN notice.
    """
    if found and not any(all(name in record for name in REQUIRED) for record in found):
        raise ValueError(f"The Illinois WARN search no longer has field(s): {', '.join(REQUIRED)}")
    rows: list[dict[str, Any]] = []
    for record in found:
        ref = _text(record.get("IebsId"))
        company = _text(record.get("LocationName"))
        notice_date = _date(record.get("InitialReportDate"))
        if not ref or not company or not notice_date or record.get("WarnNotice") is False:
            continue
        for effective_date, workers in _layoffs(record):
            rows.append(
                {
                    "state": STATE,
                    "county": "",
                    "notice_date": notice_date,
                    "processed_date": None,
                    "effective_date": effective_date,
                    "company": company,
                    "layoff_closure": _text(record.get("Reason")),
                    "employees": workers,
                    "address": _text(record.get("LocationAddress")),
                    "industry": _text(record.get("IndustryName")) or None,
                    "city": _text(record.get("City")) or None,
                    "region": _region(record.get("Lwia")),
                    # The agency's own ID for the event: an amended notice
                    # keeps it, and each site of a filing has its own.
                    "notice_ref": ref,
                }
            )
    return rows


def _since() -> dt.date:
    """1 January of the year before the current one."""
    return dt.date(dt.datetime.now(dt.UTC).year - HISTORY_YEARS, 1, 1)


def search(origin: str, since: dt.date | None) -> list[dict[str, Any]]:
    """The records last reported on or after `since` (every record for None), page by page."""
    query = {**QUERY, "lastDateReportedStart": since.isoformat() if since else None}
    found: dict[str, dict[str, Any]] = {}
    total: Any = None
    headers = {"User-Agent": fetch.USER_AGENT, "Accept": "application/json"}
    with httpx.Client(headers=headers, timeout=fetch.TIMEOUT, follow_redirects=True) as http:
        for page in range(MAX_PAGES):
            if page:
                time.sleep(PAUSE)
            skip = page * PAGE_SIZE
            body = {**query, "take": PAGE_SIZE, "skip": skip, "pageNumber": page}
            res = http.post(origin, json=body)
            res.raise_for_status()
            payload = res.json()
            batch = records(payload)
            for record in batch:
                found[_text(record.get("IebsId")) or f"#{len(found)}"] = record
            total = payload.get("Total")
            if not batch or not isinstance(total, int) or skip + PAGE_SIZE >= total:
                break
        else:
            raise ValueError(f"{origin} still had records after {MAX_PAGES} pages")
    if isinstance(total, int) and len(found) < total:
        raise ValueError(
            f"{origin} said {total} records but gave {len(found)}: pages overlapped or fell short"
        )
    return list(found.values())


def load(
    url: str | None = None, file: str | Path | None = None
) -> tuple[list[dict[str, Any]], str]:
    """The list's rows and where they came from (a saved answer, or the search's URL)."""
    if file:
        return parse(records(json.loads(Path(file).read_text(encoding="utf-8")))), str(file)
    origin = url or SEARCH
    return parse(search(origin, _since())), origin
