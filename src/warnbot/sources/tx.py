"""Texas: the Workforce Commission's WARN dataset on the Texas Open Data Portal.

TWC publishes the same listings as yearly workbooks on twc.texas.gov, but that
site answers automated requests with a browser challenge. The portal copy is
TWC's own, is updated on working days and has a plain JSON API (Socrata), so
this source reads the portal. It carries notices from 2019 on in one dataset
of a few thousand rows, read whole each run.

Texas reports no address, layoff type or industry; it does report the city
and the Workforce Development Area (stored as the region).
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

import httpx

from warnbot import fetch

log = logging.getLogger(__name__)

STATE = "TX"
PAGE = "https://data.texas.gov/d/8w53-c4f6"
DATASET = "https://data.texas.gov/resource/8w53-c4f6.json"
LIMIT = 50_000  # far above the dataset's size; reaching it means rows were cut off

# Dataset field -> row field.
FIELDS = {
    "job_site_name": "company",
    "notice_date": "notice_date",
    "wfdd_received_date": "processed_date",
    "layoff_date": "effective_date",
    "total_layoff_number": "employees",
    "county_name": "county",
    "city_name": "city",
    "wda_name": "region",
}


def _text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value)).strip() if value is not None else ""


def _date(value: Any) -> str | None:
    """'2026-12-08T00:00:00.000' -> '2026-12-08'."""
    match = re.match(r"\d{4}-\d{2}-\d{2}", str(value or ""))
    return match.group(0) if match else None


def _int(value: Any) -> int | None:
    try:
        return int(float(str(value).replace(",", "")))
    except TypeError, ValueError:
        return None


def _county(value: Any) -> str:
    """'Wharton' -> 'Wharton County', the form California's report uses."""
    name = _text(value)
    return f"{name} County" if name and not name.lower().endswith("county") else name


def parse(records: Any) -> list[dict[str, Any]]:
    """Rows from the dataset's JSON records; records without a site or notice date are skipped."""
    if not isinstance(records, list):
        raise ValueError(f"Expected a list of records from {DATASET}, got {type(records).__name__}")
    unknown = sorted({k for r in records if isinstance(r, dict) for k in r} - set(FIELDS))
    if unknown:
        log.warning("Unrecognised Texas dataset field(s), ignored: %s", ", ".join(unknown))
    rows: list[dict[str, Any]] = []
    for record in records:
        if not isinstance(record, dict):
            continue
        company = _text(record.get("job_site_name"))
        notice_date = _date(record.get("notice_date"))
        if not company or not notice_date:
            continue
        rows.append(
            {
                "state": STATE,
                "county": _county(record.get("county_name")),
                "notice_date": notice_date,
                "processed_date": _date(record.get("wfdd_received_date")),
                "effective_date": _date(record.get("layoff_date")),
                "company": company,
                "layoff_closure": "",
                "employees": _int(record.get("total_layoff_number")),
                "address": "",
                "industry": None,
                "city": _text(record.get("city_name")) or None,
                "region": _text(record.get("wda_name")) or None,
            }
        )
    return rows


def load(
    url: str | None = None, file: str | Path | None = None
) -> tuple[list[dict[str, Any]], str]:
    """The dataset's rows and where they came from (a JSON file, or the dataset's URL)."""
    if file:
        return parse(json.loads(Path(file).read_text(encoding="utf-8"))), str(file)
    origin = url or DATASET
    res = httpx.get(
        origin,
        params={"$limit": LIMIT, "$order": "notice_date, job_site_name"},
        headers={"User-Agent": fetch.USER_AGENT, "Accept": "application/json"},
        timeout=fetch.TIMEOUT,
        follow_redirects=True,
    )
    res.raise_for_status()
    records = res.json()
    if isinstance(records, list) and len(records) >= LIMIT:
        raise ValueError(f"{origin} returned {LIMIT} records: the dataset outgrew one request")
    return parse(records), origin
