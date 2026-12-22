"""What holds for every state's source. What is particular to one is in its own file."""

from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest
from pypdf.errors import PyPdfError

from tests.conftest import Clock, make_report, row
from tests.test_sources import TEXAS
from tests.web import serve
from warnbot import db, site, sources
from warnbot.store import EXTRA_FIELDS, OPTIONAL_FIELDS, ROW_FIELDS, Store

FIXTURES = Path(__file__).parent / "fixtures"
STATES = sorted(sources.SOURCES)

# A saved copy of each state's publication. California's and Texas's are built
# below; a new source needs a line here.
SAVED = {
    "AK": "ak/warn_notices.html",
    "AL": "al/warn-list.csv",
    "AZ": "az/page-1.html",
    "DC": "dc/warn-2026.html",
    "DE": "joblink/de.html",
    "FL": "fl/records-2026.html",
    "GA": "ga/notices.json",
    "HI": "hi/warn-notices.html",
    "IA": "ia/warn-log.xlsx",
    "ID": "id/idaho-warn-notices.pdf",
    "IL": "il/search-warn.json",
    "IN": "in/current-warn-notices.html",
    "KS": "joblink/ks.html",
    "KY": "ky/warn-report.csv",
    "MA": "ma/WARN-Report-FY2026.xlsx",
    "MD": "md/warn.html",
    "ME": "joblink/me.html",
    "MS": "ms/warn-py2026-q1.pdf",
    "MT": "mt/warn-notices.xlsx",
    "NC": "nc/summary-list-2026.html",
    "ND": "nd/warn-notices.pdf",
    "NE": "ne/warn-listing.html",
    "NJ": "nj/WARN_Notice_Archive.xlsx",
    "NY": "ny/warn_list.csv",
    "OH": "oh/2026-warn-notice.csv",
    "OR": "or/warn-page-1.html",
    "PA": "pa/warn-notices.html",
    "RI": "ri/warn-report.xlsx",
    "SC": "sc/warn-report-2026.pdf",
    "SD": "sd/warn_notices.html",
    "UT": "ut/warn-notices.html",
    "VA": "va/warn-notices.html",
    "VT": "joblink/vt.html",
    "WA": "wa/page-1.html",
    "WI": "wi/layoff-notices-2026.html",
}


def saved(state: str, tmp_path: Path) -> Path:
    path = tmp_path / "report"
    if state == "CA":
        path.write_bytes(make_report([row("Acme Corp", "2026-12-01", "2027-02-01", 25)]))
    elif state == "TX":
        path.write_text(json.dumps(TEXAS), encoding="utf-8")
    else:
        return FIXTURES / SAVED[state]
    return path


def check_rows(state: str, rows: list[dict[str, Any]]) -> None:
    """The shape store.py, company.py and site.py rely on."""
    assert rows
    required = {"state", *ROW_FIELDS}
    for r in rows:
        assert required <= set(r) <= required | {*EXTRA_FIELDS, *OPTIONAL_FIELDS}, r
        assert r["state"] == state
        assert r["company"] and r["company"] == r["company"].strip(), r
        dt.date.fromisoformat(r["notice_date"])
        for name in ("processed_date", "effective_date"):
            if r[name] is not None:
                dt.date.fromisoformat(r[name])
        assert r["employees"] is None or (type(r["employees"]) is int and r["employees"] >= 0), r


@pytest.mark.parametrize("state", STATES)
def test_rows_are_recorded_once_and_published(state: str, tmp_path: Path, clock: Clock) -> None:
    clock("2026-12-12T06:30:00+00:00")  # the fixtures' time: Alabama keeps two years of a file
    load = sources.get(state).load
    rows, _ = load(None, saved(state, tmp_path))
    check_rows(state, rows)

    store = Store(db.connect(":memory:"))
    assert store.record(rows, seed=True)
    recorded = store.recent_rows("1900-01-01")
    assert store.record(load(None, saved(state, tmp_path))[0], seed=True) == []
    assert len(store.recent_rows("1900-01-01")) == len(recorded)  # no row is new a second time
    assert site.build(recorded, tmp_path / "public", "https://example.org/")["states"] == 1


@pytest.mark.parametrize("status", [403, 503])
@pytest.mark.parametrize("state", STATES)
def test_a_refusal_fails_the_run(state: str, status: int, monkeypatch: pytest.MonkeyPatch) -> None:
    asked = serve(monkeypatch, lambda _: httpx.Response(status, text="<html>Denied</html>"))
    with pytest.raises(httpx.HTTPStatusError):
        sources.get(state).load(None, None)
    # California's page failing leaves its last known address to try; no other goes on.
    assert len(asked) == (2 if state == "CA" else 1)


@pytest.mark.parametrize("state", [s for s in STATES if s != "CA"])
def test_a_page_that_is_not_the_list_fails_the_run(
    state: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Status 200 all the same: a bot check, a maintenance notice, a page that moved.
    page = "<html><body><h1>Just a moment...</h1></body></html>"
    serve(monkeypatch, lambda _: httpx.Response(200, text=page))
    with pytest.raises((ValueError, PyPdfError)):
        sources.get(state).load(None, None)


def test_the_window_begins_the_year_before(clock: Clock) -> None:
    clock("2027-01-01T00:10:00+00:00")
    windows = {
        name: module._since()
        for name, module in sys.modules.items()
        if name.startswith("warnbot.sources.") and hasattr(module, "_since")
    }
    assert len(windows) >= 14
    assert {name: day for name, day in windows.items() if day != dt.date(2026, 1, 1)} == {}
