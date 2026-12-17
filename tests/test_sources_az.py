from __future__ import annotations

import datetime as dt
from pathlib import Path

import httpx
import pytest

from tests.conftest import Clock
from warnbot import store
from warnbot.sources import az, joblink

# Pages of the WARN search as fetched by warnBot on 2026-12-12, cut down to the
# page's main part and a few records each.
FIXTURES = Path(__file__).parent / "fixtures" / "az"
FIRST = FIXTURES / "page-1.html"  # has a "Next" link
LAST = FIXTURES / "page-5.html"  # has none
NO_MATCHES = FIXTURES / "no-matches.html"  # a page past the last


def serve(monkeypatch: pytest.MonkeyPatch, pages: list[Path]) -> list[httpx.Request]:
    """Answer each request with the next page; returns the requests as they arrive."""
    asked: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(request)
        return httpx.Response(200, content=pages[len(asked) - 1].read_bytes())

    real = httpx.Client

    def client(**kwargs: object) -> httpx.Client:
        return real(transport=httpx.MockTransport(handler), **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(httpx, "Client", client)
    monkeypatch.setattr(joblink, "DELAY", 0)
    return asked


def test_arizona_records_become_rows() -> None:
    rows, origin = az.load(None, FIRST)
    assert origin == str(FIRST)
    assert len(rows) == 9
    assert rows[0] == {
        "state": "AZ",
        "county": "Maricopa County",
        "notice_date": "2025-01-14",
        "processed_date": None,
        "effective_date": None,  # the table has no layoff date,
        "company": "Safeway Inc.",
        "layoff_closure": "",  # nothing on closure or layoff
        "employees": None,  # and no number of workers
        "address": "Phoenix 85027",
        "industry": None,
        "city": "Phoenix",
        "region": "City of Phoenix",
        "notice_ref": "843",  # the record's ID in its link
    }
    assert set(rows[0]) == {"state", *store.ROW_FIELDS, *store.EXTRA_FIELDS, "notice_ref"}


def test_each_site_of_a_filing_is_a_notice_of_its_own() -> None:
    rows, _ = az.load(None, FIRST)
    sites = [row for row in rows if row["company"] == "LUKE Holding Inc."]
    assert [(row["city"], row["county"], row["notice_ref"]) for row in sites] == [
        ("Nogales", "Santa Cruz County", "855"),
        ("Yuma", "Yuma County", "853"),
        ("Tucson", "Pima County", "854"),
    ]
    assert len({store.notice_key(row) for row in sites}) == 3


def test_an_address_outside_arizona_is_not_the_city() -> None:
    rows, _ = az.load(None, FIRST)
    places = {row["notice_ref"]: (row["city"], row["address"], row["county"]) for row in rows}
    assert places["869"] == (None, "Oakland 94612", "Maricopa County")
    # Southeastern Arizona is several counties.
    assert places["870"] == (None, "Falls Church 22042", "")
    assert places["849"] == ("Coolidge", "Coolidge 85128", "Pinal County")


def test_a_company_name_is_trimmed() -> None:
    rows = az.parse(FIRST.read_text(encoding="utf-8"))
    assert [row["company"] for row in rows if row["notice_ref"] == "869"] == ["Block, INC."]


def test_the_sorted_heading_and_the_last_page_read_the_same() -> None:
    rows = az.parse(LAST.read_text(encoding="utf-8"))
    assert [(row["notice_ref"], row["notice_date"], row["region"]) for row in rows] == [
        ("1001", "2026-09-24", "Coconino County"),
        ("1015", "2026-11-16", "Yuma County"),
        ("1016", "2026-11-16", "Pima"),
        ("1018", "2026-12-02", "City of Phoenix"),
    ]


def test_dates_and_areas() -> None:
    assert joblink._date("Sep 04, 2025") == "2025-09-04"
    assert joblink._date("Feb 30, 2025") is None
    assert joblink._date("") is None
    assert joblink._area("2003 - ARIZONA@WORK - Pinal") == "Pinal"
    assert (
        joblink._area("11 - ARIZONA@WORK - Mohave and La Paz Counties")
        == "Mohave and La Paz Counties"
    )


def test_a_run_searches_from_last_january_and_follows_next(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked = serve(monkeypatch, [FIRST, LAST])
    monkeypatch.setattr(joblink, "_since", lambda: dt.date(2025, 1, 1))  # the fixture's window
    rows, origin = az.load()
    assert origin == az.LIST and len(rows) == 13
    assert len({row["notice_ref"] for row in rows}) == 13
    first, second = asked
    assert first.method == second.method == "GET"
    assert str(first.url).split("?")[0] == az.LIST
    assert dict(first.url.params) == {
        "q[notice_eq]": "true",
        "q[s]": "notice_on asc",
        "commit": "Search",
        "q[notice_on_gteq]": "2025-01-01",
    }
    # The second request is the first page's own "Next" link.
    assert str(second.url).split("?")[0] == az.LIST
    assert second.url.params["page"] == "2"
    assert second.url.params["q[s]"] == "notice_on asc"
    assert "warnBot" in first.headers["user-agent"]


def test_the_window_begins_the_year_before(clock: Clock) -> None:
    clock("2027-01-01T00:10:00+00:00")
    assert joblink._since() == dt.date(2026, 1, 1)


def test_a_record_seen_on_two_pages_is_one_row(monkeypatch: pytest.MonkeyPatch) -> None:
    serve(monkeypatch, [FIRST, FIRST, LAST])
    rows, pages = az.read(dt.date(2025, 1, 1))
    assert pages == 3 and len(rows) == 13


def test_the_whole_list_is_asked_for_without_a_date(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = serve(monkeypatch, [LAST])
    rows, pages = az.read(None)
    assert pages == 1 and len(rows) == 4
    assert "q[notice_on_gteq]" not in asked[0].url.params


def test_a_search_that_stops_filtering_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    serve(monkeypatch, [FIRST])
    with pytest.raises(ValueError, match="no longer filters"):
        az.read(dt.date(2026, 1, 1))


def test_paging_that_never_ends_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(joblink, "MAX_PAGES", 3)
    serve(monkeypatch, [FIRST] * 4)
    with pytest.raises(ValueError, match="more than 3 pages"):
        az.read(dt.date(2025, 1, 1))


def test_a_search_with_no_matches_is_no_rows() -> None:
    assert az.parse(NO_MATCHES.read_text(encoding="utf-8")) == []


def test_a_page_without_the_table_is_refused() -> None:
    with pytest.raises(ValueError, match="No notice table"):
        az.parse("<html><body>Just a moment...</body></html>")


@pytest.mark.live
def test_live_arizona_search_answers() -> None:
    rows, _ = az.load()
    assert len(rows) > 20
    assert all(row["state"] == "AZ" and row["notice_ref"].isdigit() for row in rows)
    assert min(row["notice_date"] for row in rows) >= f"{dt.datetime.now(dt.UTC).year - 1}-01-01"
