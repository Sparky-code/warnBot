"""Georgia: the Technical College System of Georgia's public list of WARN notices.

TCSG's Office of Workforce Development takes WARN notices through a form on
tcsg.edu and lists the approved ones, from January 2023 on, in a table on its
"WARN Public View" page. The table has no file behind it: the page fills it
from the site's own data endpoint, with a request the page itself describes
(the endpoint, a short-lived token and the column names). This source reads
the page, then asks the endpoint for the whole list once: two requests a run,
spaced as the site's robots.txt asks.

The list carries the company, the date the notice was submitted and the
number of employees. County, address, layoff type and separation date are
only on each notice's own page (one request per notice), which this source
does not read.
"""

from __future__ import annotations

import html
import json
import logging
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx

from warnbot import fetch

log = logging.getLogger(__name__)

STATE = "GA"
PAGE = "https://www.tcsg.edu/warn-public-view/"
SITE = "https://www.tcsg.edu/"
CRAWL_DELAY = 3  # seconds between requests, from tcsg.edu/robots.txt

# Table column -> what it holds. Only the row fields among them are stored.
FIELDS = {
    "gv_96": "id",  # GA WARN ID, linked to the notice's own page
    "gv_4": "company",
    "gv_date_created": "notice_date",  # "Submitted Date"
    "gv_97": "employees",  # "Total Number of Affected Employees"
    "gv_id": "entry",  # hidden sort column, always empty
}
COLUMNS = tuple(FIELDS)  # the table's column order when this was written
REQUIRED = ("gv_4", "gv_date_created")

_CONFIG = re.compile(r"const config = (?=\{)")


def _text(value: Any) -> str:
    """Cell text: tags dropped, entities decoded ('Bath &amp; Beyond' -> 'Bath & Beyond')."""
    if value is None:
        return ""
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", str(value)))).strip()


def _date(value: Any) -> str | None:
    """'January 17, 2023' -> '2023-01-17'."""
    try:
        return datetime.strptime(_text(value), "%B %d, %Y").date().isoformat()
    except ValueError:
        return None


def _int(value: Any) -> int | None:
    try:
        return int(float(_text(value).replace(",", "")))
    except ValueError:
        return None


def _cells(record: Any, width: int) -> list[Any] | None:
    """A record's cells in column order.

    The endpoint sends a record either as a list of cells or, when the notice
    has a map marker, as an object keyed "0", "1", ... plus "gv_marker".
    """
    if isinstance(record, list):
        return record
    if isinstance(record, dict):
        return [record.get(str(i)) for i in range(width)]
    return None


def parse(payload: Any, columns: tuple[str, ...] | list[str] = COLUMNS) -> list[dict[str, Any]]:
    """Rows from the endpoint's answer; records without a company or submitted date are skipped.

    columns names the table's columns in order, as the page declares them.
    """
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise ValueError(f"Expected an object with a list of records from {PAGE}")
    missing = [c for c in REQUIRED if c not in columns]
    if missing:
        raise ValueError(f"The table on {PAGE} no longer has column(s): {', '.join(missing)}")
    unknown = sorted(set(columns) - set(FIELDS))
    if unknown:
        log.warning("Unrecognised Georgia table column(s), ignored: %s", ", ".join(unknown))
    at = {name: i for i, name in enumerate(columns)}
    rows: list[dict[str, Any]] = []
    for record in payload["data"]:
        cells = _cells(record, len(columns))
        if cells is None:
            continue

        def cell(name: str, cells: list[Any] = cells) -> Any:
            i = at.get(name)
            return cells[i] if i is not None and i < len(cells) else None

        company = _text(cell("gv_4"))
        notice_date = _date(cell("gv_date_created"))
        if not company or not notice_date:
            continue
        rows.append(
            {
                "state": STATE,
                "county": "",
                "notice_date": notice_date,
                "processed_date": None,
                "effective_date": None,
                "company": company,
                "layoff_closure": "",
                "employees": _int(cell("gv_97")),
                "address": "",
                "industry": None,
                "city": None,
                "region": None,
                # Two notices can share a company and a date (Walmart,
                # 2024-06-14); the WARN ID tells them apart.
                "notice_ref": _text(cell("gv_96")) or None,
            }
        )
    total = payload.get("recordsTotal")
    if isinstance(total, int) and total != len(payload["data"]):
        raise ValueError(f"{PAGE} sent {len(payload['data'])} of {total} records")
    return rows


def table_config(page: str) -> dict[str, Any]:
    """The table's settings, as the page's own script declares them."""
    for match in _CONFIG.finditer(page):
        try:
            config, _ = json.JSONDecoder().raw_decode(page, match.end())
        except ValueError:
            continue
        ajax = config.get("ajax") if isinstance(config, dict) else None
        if (
            isinstance(ajax, dict)
            and str(ajax.get("url", "")).startswith(SITE)
            and isinstance(ajax.get("data"), dict)
            and isinstance(config.get("columns"), list)
        ):
            return dict(config)
    raise ValueError(f"No table settings found on {PAGE}")


def _flatten(prefix: str, value: Any, out: dict[str, str]) -> None:
    """Nested settings as form fields: {"a": {"b": 1}} -> a[b]=1."""
    if isinstance(value, dict):
        for key, item in value.items():
            _flatten(f"{prefix}[{key}]" if prefix else str(key), item, out)
    elif isinstance(value, bool):
        out[prefix] = "true" if value else "false"
    else:
        out[prefix] = "" if value is None else str(value)


def list_request(config: dict[str, Any]) -> tuple[str, dict[str, str], list[str]]:
    """The endpoint, the form asking it for every record, and the column names."""
    columns = [str(c.get("name", "")) for c in config["columns"] if isinstance(c, dict)]
    form = {"draw": "1", "start": "0", "length": "-1"}  # -1: the table's own "All" choice
    for i, name in enumerate(columns):
        form[f"columns[{i}][data]"] = str(i)
        form[f"columns[{i}][name]"] = name
    form["order[0][column]"] = str(len(columns) - 1)
    form["order[0][dir]"] = "asc"
    _flatten("", config["ajax"]["data"], form)
    return str(config["ajax"]["url"]), form, columns


def load(
    url: str | None = None, file: str | Path | None = None
) -> tuple[list[dict[str, Any]], str]:
    """The list's rows and where they came from (a saved answer, or the page's URL)."""
    if file:
        return parse(json.loads(Path(file).read_text(encoding="utf-8"))), str(file)
    origin = url or PAGE
    headers = {"User-Agent": fetch.USER_AGENT}
    with httpx.Client(headers=headers, timeout=fetch.TIMEOUT, follow_redirects=True) as http:
        page = http.get(origin)
        page.raise_for_status()
        endpoint, form, columns = list_request(table_config(page.text))
        time.sleep(CRAWL_DELAY)
        res = http.post(endpoint, data=form, headers={"Accept": "application/json"})
        res.raise_for_status()
        return parse(res.json(), columns), origin
