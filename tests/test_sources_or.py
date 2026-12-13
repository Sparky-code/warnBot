from __future__ import annotations

import datetime as dt
import time
from pathlib import Path

import httpx
import pytest

from warnbot import fetch, store
from warnbot.sources import or_

# Pages 1, 2 and 5 of the list as a GitHub runner fetched them on 2026-12-13,
# each cut to the table, five, four and three of its twenty records, and the pager.
FIXTURES = Path(__file__).parent / "fixtures" / "or"
PAGE1 = FIXTURES / "warn-page-1.html"
PAGE2 = FIXTURES / "warn-page-2.html"
PAGE5 = FIXTURES / "warn-page-5.html"
NO_NEXT = (
    '<li class="disabled PagedList-skipToNext"><a rel="next">»</a></li>'
    '<li class="disabled PagedList-skipToLast"><a>»»</a></li>'
)


def last(path: Path) -> bytes:
    """The page as if it were the last: its next arrow is no link."""
    page = path.read_text(encoding="utf-8")
    start = page.index('<li class="PagedList-skipToNext">')
    end = page.index("</ul>", start)
    return (page[:start] + NO_NEXT + page[end:]).encode()


def serve(monkeypatch: pytest.MonkeyPatch, answers: list[httpx.Response]) -> list[httpx.Request]:
    asked: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(request)
        return answers[len(asked) - 1]

    real = httpx.Client

    def client(**kwargs: object) -> httpx.Client:
        return real(transport=httpx.MockTransport(handler), **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(httpx, "Client", client)
    monkeypatch.setattr(or_, "DELAY", 0)
    monkeypatch.setattr(or_, "_since", lambda: dt.date(2025, 1, 1))
    return asked


def by_ref(path: Path) -> dict[str, dict[str, object]]:
    return {row["notice_ref"]: row for row in or_.load(None, path)[0]}


def test_oregon_records_become_rows() -> None:
    rows, origin = or_.load(None, PAGE1)
    assert origin == str(PAGE1)
    assert len(rows) == 5
    assert rows[0] == {
        "state": "OR",
        "county": "",
        "notice_date": "2026-12-08",
        "processed_date": None,
        "effective_date": None,
        "company": "Lululemon USA, Inc",
        "layoff_closure": "Large Layoff - 10 or more workers",
        "employees": 53,
        "address": "Sumner, WA",
        "industry": None,
        "city": None,
        "region": None,
        "notice_ref": "9677",
    }
    assert set(rows[0]) == {"state", *store.ROW_FIELDS, *store.EXTRA_FIELDS, "notice_ref"}


def test_layoff_types_are_kept_as_typed_and_small_layoffs_too() -> None:
    rows = by_ref(PAGE1)
    # Typed with two spaces before the 1.
    assert (rows["9673"]["layoff_closure"], rows["9673"]["employees"]) == (
        "Small Layoff 1 – 10 workers",
        4,
    )
    assert rows["9650"]["layoff_closure"] == "Reduction"
    assert rows["9556"]["layoff_closure"] == "Permanent closure"


def test_an_oregon_town_is_the_city_and_any_other_the_address() -> None:
    rows = by_ref(PAGE1)
    assert (rows["9651"]["city"], rows["9651"]["address"]) == ("Portland", "")
    assert (rows["9673"]["city"], rows["9673"]["address"]) == (None, "Cincinnati, OH")
    assert or_._place("Bend, OR") == ("Bend", "")
    assert or_._place("") == (None, "")


def test_dates_drop_the_time() -> None:
    assert or_._date("12/8/2026 12:00:00 AM") == "2026-12-08"
    assert or_._date("2/30/2026 12:00:00 AM") is None
    assert or_._date("") is None


def test_a_track_number_is_one_notice() -> None:
    rows, _ = or_.load(None, PAGE1)
    assert len({store.notice_key(row) for row in rows}) == len(rows)


def test_a_run_reads_pages_until_one_reaches_past_the_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked = serve(
        monkeypatch,
        [httpx.Response(200, content=path.read_bytes()) for path in (PAGE1, PAGE2, PAGE5)],
    )
    rows, origin = or_.load()
    assert [str(r.url) for r in asked] == [f"{or_.LIST}?page={n}" for n in (1, 2, 3)]
    assert origin == str(asked[0].url)
    assert all(r.headers["User-Agent"] == fetch.USER_AGENT for r in asked)
    # Page 5's records from 2024 are left out; its one from January 2025 is kept.
    assert len(rows) == 5 + 4 + 1
    assert min(row["notice_date"] for row in rows) == "2025-01-09"


def test_a_run_stops_at_the_last_page(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = serve(
        monkeypatch,
        [
            httpx.Response(200, content=PAGE1.read_bytes()),
            httpx.Response(200, content=last(PAGE2)),
        ],
    )
    rows, _ = or_.load()
    assert len(asked) == 2 and len(rows) == 9
    assert or_._has_next(PAGE2.read_text(encoding="utf-8"))
    assert not or_._has_next(last(PAGE2).decode())


def test_an_empty_page_ends_the_run(monkeypatch: pytest.MonkeyPatch) -> None:
    page = PAGE1.read_text(encoding="utf-8")
    empty = page[: page.index("<tr>", page.index("</tr>"))] + "</table>"
    asked = serve(monkeypatch, [httpx.Response(200, text=empty)])
    assert or_.load()[0] == [] and len(asked) == 1


def test_the_pages_are_spaced(monkeypatch: pytest.MonkeyPatch) -> None:
    serve(
        monkeypatch,
        [httpx.Response(200, content=path.read_bytes()) for path in (PAGE1, PAGE2, PAGE5)],
    )
    waits: list[float] = []
    monkeypatch.setattr(or_, "DELAY", 1)
    monkeypatch.setattr(time, "sleep", waits.append)
    or_.load()
    assert waits == [1, 1]


def test_too_many_pages_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(or_, "MAX_PAGES", 3)
    asked = serve(monkeypatch, [httpx.Response(200, content=PAGE1.read_bytes())] * 3)
    with pytest.raises(ValueError, match="ran past 3 pages"):
        or_.load()
    assert len(asked) == 3


def test_a_refusal_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    serve(monkeypatch, [httpx.Response(403)])
    with pytest.raises(httpx.HTTPStatusError):
        or_.load()


def test_a_page_without_the_table_is_refused() -> None:
    with pytest.raises(ValueError, match="No table"):
        or_.parse("<html><body>Not found</body></html>")


@pytest.mark.live
def test_live_oregon_list_answers() -> None:
    rows, _ = or_.load()
    assert len(rows) > 20
    assert all(row["state"] == "OR" and row["notice_ref"] for row in rows)
