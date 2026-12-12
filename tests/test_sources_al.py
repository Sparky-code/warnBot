from __future__ import annotations

import datetime as dt
from pathlib import Path

import httpx
import pytest

from warnbot import fetch, store
from warnbot.sources import al

# The CSV feed as fetched by warnBot on 2026-12-12, cut down to eleven records:
# eight from 2025 and 2026, one from 2024 and two of the oldest kind.
FIXTURE = Path(__file__).parent / "fixtures" / "al" / "warn-list.csv"
SINCE = dt.date(2025, 1, 1)


@pytest.fixture(autouse=True)
def fixed_window(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(al, "_since", lambda: SINCE)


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


def test_alabama_records_become_rows() -> None:
    rows, origin = al.load(None, FIXTURE)
    assert origin == str(FIXTURE)
    assert len(rows) == 8
    assert rows[0] == {
        "state": "AL",
        "county": "",
        "notice_date": "2026-12-08",  # the initial report date
        "processed_date": None,
        "effective_date": "2027-01-02",
        "company": "BEST Crowd Management Inc.",  # the feed has two spaces for the comma
        "layoff_closure": "Closure",
        "employees": 716,
        "address": "",
        "industry": None,
        "city": "Birmingham",
        "region": None,
        "notice_ref": "AL202600019",
    }
    assert set(rows[0]) == {"state", *store.ROW_FIELDS, *store.EXTRA_FIELDS, "notice_ref"}
    assert rows[1]["city"] == "Fort Payne" and rows[1]["company"] == "Children's Place Distribution"


def test_three_sites_under_one_id_are_one_notice() -> None:
    rows, _ = al.load(None, FIXTURE)
    sites = [row for row in rows if row["notice_ref"] == "AL202500012"]
    assert [row["city"] for row in sites] == ["Semmes", "Steele", "Loxley"]
    assert len({store.notice_key(row) for row in sites}) == 1
    assert len({store.row_key(row) for row in sites}) == 3


def test_records_before_last_year_are_dropped() -> None:
    rows, _ = al.load(None, FIXTURE)
    assert min(row["notice_date"] for row in rows) == "2025-01-08"
    assert "AL202400014" not in {row["notice_ref"] for row in rows}  # reported 24 December 2024


def test_the_window_starts_on_1_january_of_last_year(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.undo()
    assert al._since() == dt.date(dt.datetime.now(dt.UTC).year - 1, 1, 1)


def test_parse_alone_reads_the_whole_history() -> None:
    rows = al.parse(FIXTURE.read_text(encoding="utf-8"))
    assert len(rows) == 11
    oldest = rows[-2:]
    assert [row["notice_ref"] for row in oldest] == ["S-9-1803", "b-135-837"]
    assert [row["layoff_closure"] for row in oldest] == ["Closing *", "Closing *"]
    assert [row["city"] for row in oldest] == [None, "Birmingham"]
    assert oldest[1]["notice_date"] == "2001-02-28"


def test_the_feed_is_read_in_one_request(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = serve(monkeypatch, httpx.Response(200, content=FIXTURE.read_bytes()))
    rows, origin = al.load()
    assert [str(request.url) for request in asked] == [al.FEED]
    assert asked[0].method == "GET"
    assert asked[0].headers["User-Agent"] == fetch.USER_AGENT
    assert origin == al.FEED and len(rows) == 8


def test_another_address_can_be_given(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = serve(monkeypatch, httpx.Response(200, content=FIXTURE.read_bytes()))
    _, origin = al.load("https://example.test/feed.csv")
    assert [str(request.url) for request in asked] == [origin] == ["https://example.test/feed.csv"]


def test_a_refusal_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    serve(monkeypatch, httpx.Response(403))
    with pytest.raises(httpx.HTTPStatusError):
        al.load()


def test_text_that_is_not_the_feed_is_refused() -> None:
    with pytest.raises(ValueError, match="No record of 8 fields"):
        al.parse("<html><body>Not found</body></html>")
    with pytest.raises(ValueError, match="No record of 8 fields"):
        al.parse("")


def test_records_of_another_shape_are_passed_over() -> None:
    text = (
        "AL202600001,Layoff,07/01/2026,09/01/2026,Short Co,Mobile,12\n"
        "AL202600002,Layoff,not a date,09/01/2026,Dateless Co,Mobile,12,1\n"
        ",Layoff,07/01/2026,09/01/2026,No ID Co,Mobile,12,2\n"
        "AL202600003,Closure,07/02/2026,,Kept Co,,unknown,3\n"
    )
    rows = al.parse(text)
    assert [row["company"] for row in rows] == ["Kept Co"]
    assert rows[0]["effective_date"] is None and rows[0]["employees"] is None
    assert rows[0]["city"] is None


@pytest.mark.live
def test_live_alabama_feed_answers() -> None:
    rows, origin = al.load()
    assert origin == al.FEED
    assert len(rows) > 20
    assert all(row["state"] == "AL" and row["notice_ref"] for row in rows)
    assert min(row["notice_date"] for row in rows) >= al._since().isoformat()
