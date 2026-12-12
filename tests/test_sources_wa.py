from __future__ import annotations

import datetime as dt
from pathlib import Path
from urllib.parse import parse_qs

import httpx
import pytest

from warnbot import store
from warnbot.sources import wa

# Pages of the ESD table as read on 2026-12-11, cut down to a few records each.
# The form's state fields are shortened and the notice files' IDs blanked.
FIXTURES = Path(__file__).parent / "fixtures" / "wa"
FIRST = FIXTURES / "page-1.html"  # received in 2026
ELEVENTH = FIXTURES / "page-11.html"  # 2025
TWENTY_FIRST = FIXTURES / "page-21.html"  # 2024, before the notices had files
FORTY_FIRST = FIXTURES / "page-41.html"  # 2020
LAST = FIXTURES / "page-105.html"  # 2004, the oldest record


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
    monkeypatch.setattr(wa, "DELAY", 0)
    return asked


def test_washington_records_become_rows() -> None:
    rows, origin = wa.load(None, FIRST)
    assert origin == str(FIRST)
    assert len(rows) == 6
    assert rows[0] == {
        "state": "WA",
        "county": "",
        "notice_date": "2026-12-08",  # the date ESD received it
        "processed_date": None,
        "effective_date": "2027-02-06",
        "company": "Silgan Unicep Packaging LLC",
        "layoff_closure": "Closure Permanent",
        "employees": 90,
        "address": "",
        "industry": None,
        "city": "Spokane",
        "region": None,
        "notice_ref": "Silgan Unicep Packaging LLC | 2026-12-08",
    }
    assert set(rows[0]) == {"state", *store.ROW_FIELDS, *store.EXTRA_FIELDS, "notice_ref"}


def test_a_location_that_is_not_one_place_is_kept_as_typed() -> None:
    rows, _ = wa.load(None, FIRST)
    places = {row["company"]: (row["city"], row["address"]) for row in rows}
    assert places["Fred Meyer"] == ("Tacoma", "")
    assert places["Catalight Foundation"] == (None, "Teleworking in State")
    assert places["Alaska Airlines"] == (None, "Seattle, Spokane, Renton")
    assert places["Comcast"] == (None, "Statewide")
    assert wa._place("Spokane Valley, WA") == ("Spokane Valley", "", "")
    assert wa._place("Joint Base Lewis McChord") == ("Joint Base Lewis McChord", "", "")
    assert wa._place("King County") == (None, "King County", "")
    assert wa._place("King and Snohomish Counties") == (None, "", "King and Snohomish Counties")
    assert wa._place("Not Provided") == (None, "", "")


def test_older_records_without_a_notice_file_read_the_same() -> None:
    rows = wa.parse(TWENTY_FIRST.read_text(encoding="utf-8"))
    assert [(r["company"], r["city"], r["notice_date"]) for r in rows] == [
        ("Paradigm Delivery LLC", "Airway Heights", "2024-05-09"),
        ("Plug Power, Inc.", "Spokane Valley", "2024-04-11"),
        ("Volta Charging Industries, LLC", None, "2024-04-01"),
    ]


def test_the_two_parts_of_one_filing_are_one_notice() -> None:
    rows = wa.parse(FORTY_FIRST.read_text(encoding="utf-8"))
    temporary, permanent = (r for r in rows if r["company"].startswith("Hyatt"))
    assert (temporary["layoff_closure"], temporary["employees"]) == ("Layoff Temporary", 49)
    assert (permanent["layoff_closure"], permanent["employees"]) == ("Layoff Permanent", 50)
    assert store.notice_key(temporary) == store.notice_key(permanent)
    assert store.row_key(temporary) != store.row_key(permanent)
    assert len({store.notice_key(row) for row in rows}) == 3


def test_the_notice_file_is_never_kept() -> None:
    for path in (FIRST, ELEVENTH):
        rows, _ = wa.load(None, path)
        assert not any(
            "DownloadFile" in str(v) or ".pdf" in str(v) for r in rows for v in r.values()
        )


def test_pages_are_read_until_one_is_too_old(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = serve(monkeypatch, [FIRST, ELEVENTH, TWENTY_FIRST, FORTY_FIRST])
    monkeypatch.setattr(wa, "_since", lambda: dt.date(2025, 1, 1))
    rows, origin = wa.load()
    assert origin == wa.LIST
    assert len(asked) == 3  # the 2024 page ends the run; the 2020 one is never asked for
    assert [len([r for r in rows if r["notice_date"].startswith(y)]) for y in ("2026", "2025")] == [
        6,
        4,
    ]
    assert len(rows) == 10

    first, second, third = asked
    assert first.method == "GET" and str(first.url) == wa.LIST
    assert all(r.headers["User-Agent"].startswith("warnBot/") for r in asked)
    form = parse_qs(second.content.decode(), keep_blank_values=True)
    assert second.method == "POST"
    assert form["__EVENTTARGET"] == ["ucPSW$gvMain"]
    assert form["__EVENTARGUMENT"] == ["Page$2"]  # the page after the one shown
    assert form["__VIEWSTATE"] == ["dHJpbW1lZA=="]  # the page's own form fields go back
    assert form["__EVENTVALIDATION"] == ["dHJpbW1lZA=="]
    assert form["ucPSW$txtSearch"] == [""]
    assert parse_qs(third.content.decode())["__EVENTARGUMENT"] == ["Page$12"]


def test_reading_everything_stops_at_the_last_page(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = serve(monkeypatch, [FIRST, FORTY_FIRST, LAST])
    rows, pages = wa.read(None)
    assert (len(rows), pages, len(asked)) == (11, 3, 3)
    assert rows[-1]["company"] == "Software Spectrum"
    assert rows[-1]["notice_date"] == "2004-01-12"


def test_a_page_that_does_not_move_on_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    serve(monkeypatch, [FIRST, FIRST])
    with pytest.raises(ValueError, match="did not move on"):
        wa.read(None)


def test_washington_refuses_a_page_without_the_table() -> None:
    with pytest.raises(ValueError, match="No notice table"):
        wa.parse("<html><body>Service unavailable</body></html>")


def test_washington_refuses_a_table_without_its_columns() -> None:
    table = '<table id="ucPSW_gvMain"><tr><th>Company</th><th>Location</th></tr></table>'
    with pytest.raises(ValueError, match="received date"):
        wa.parse(table)


def test_washington_reports_an_unrecognised_column(caplog: pytest.LogCaptureFixture) -> None:
    table = (
        '<table id="ucPSW_gvMain"><tr><th>Company</th><th>Received Date</th><th>NAICS</th></tr>'
        "<tr><td>Acme</td><td>1/2/2026</td><td>62</td></tr>"
        "<tr><td>No date</td><td>&nbsp;</td><td>62</td></tr></table>"
    )
    with caplog.at_level("WARNING", logger="warnbot.sources.wa"):
        [row] = wa.parse(table)
    assert (row["company"], row["notice_date"], row["employees"]) == ("Acme", "2026-01-02", None)
    assert "naics" in caplog.text


@pytest.mark.live
def test_washington_table_loads() -> None:
    """Two pages of the real table: the first, and the one its own link leads to."""
    since = dt.datetime.now(dt.UTC).date() - dt.timedelta(days=45)
    rows, pages = wa.read(since)
    assert pages >= 2
    assert all(r["state"] == "WA" and r["company"] and r["notice_date"] for r in rows)
    assert all(r["notice_date"] >= since.isoformat() for r in rows)
