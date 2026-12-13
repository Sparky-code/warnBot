from __future__ import annotations

import datetime as dt
from pathlib import Path

import httpx
import pytest

from warnbot import fetch, store
from warnbot.sources import ne

# The listing as a GitHub runner fetched it on 2026-12-13, cut to seven records.
FIXTURE = Path(__file__).parent / "fixtures" / "ne" / "warn-listing.html"


def serve(monkeypatch: pytest.MonkeyPatch, answer: httpx.Response) -> list[httpx.Request]:
    asked: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(request)
        return answer

    real = httpx.Client

    def client(**kwargs: object) -> httpx.Client:
        return real(transport=httpx.MockTransport(handler), **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(httpx, "Client", client)
    return asked


def test_nebraska_records_become_rows() -> None:
    rows, origin = ne.load(None, FIXTURE)
    assert origin == str(FIXTURE)
    assert len(rows) == 7
    assert rows[1] == {
        "state": "NE",
        "county": "",
        "notice_date": "2026-11-04",
        "processed_date": None,
        "effective_date": None,
        "company": "Alphia, Inc",
        "layoff_closure": "",
        "employees": 93,
        "address": "",
        "industry": None,
        "city": "Pawnee City",
        "region": None,
        "notice_ref": "Alphia, Inc | 2026-11-04",
    }
    assert set(rows[1]) == {"state", *store.ROW_FIELDS, *store.EXTRA_FIELDS, "notice_ref"}


def test_two_digit_years_and_places_that_are_not_one_town() -> None:
    rows, _ = ne.load(None, FIXTURE)
    assert rows[0]["notice_date"] == "2026-10-29"  # typed "10/29/26"
    assert (rows[0]["city"], rows[0]["address"]) == (None, "Remote")
    bridal = [row for row in rows if row["company"].startswith("David")]
    assert {row["address"] for row in bridal} == {"Lincoln, Omaha"}
    assert {row["employees"] for row in bridal} == {None}  # left empty


def test_a_run_reads_the_page_once_and_keeps_the_window(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = serve(monkeypatch, httpx.Response(200, content=FIXTURE.read_bytes()))
    monkeypatch.setattr(ne, "_since", lambda: dt.date(2025, 1, 1))
    rows, origin = ne.load()
    assert [str(r.url) for r in asked] == [ne.PAGE] == [origin]
    assert asked[0].headers["User-Agent"] == fetch.USER_AGENT
    assert len(rows) == 4 and min(row["notice_date"] for row in rows) >= "2025-01-01"


def test_a_page_without_the_table_is_refused() -> None:
    with pytest.raises(ValueError, match="No table"):
        ne.parse("<html><body>Not found</body></html>")


@pytest.mark.live
def test_live_nebraska_listing_answers() -> None:
    rows, _ = ne.load()
    assert all(row["state"] == "NE" for row in rows)
