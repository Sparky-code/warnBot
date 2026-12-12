from __future__ import annotations

import datetime as dt
from pathlib import Path

import httpx
import pytest

from warnbot import store
from warnbot.sources import nc

# The 2026 summary list as fetched by warnBot on 2026-12-12, cut down to seven records.
FIXTURE = Path(__file__).parent / "fixtures" / "nc" / "summary-list-2026.html"


def serve(monkeypatch: pytest.MonkeyPatch, answers: list[httpx.Response]) -> list[str]:
    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        return answers[len(asked) - 1]

    real = httpx.Client

    def client(**kwargs: object) -> httpx.Client:
        return real(transport=httpx.MockTransport(handler), **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(httpx, "Client", client)
    return asked


def test_north_carolina_records_become_rows() -> None:
    rows, origin = nc.load(None, FIXTURE)
    assert origin == str(FIXTURE)
    assert len(rows) == 7
    assert rows[0] == {
        "state": "NC",
        "county": "New Hanover County",
        "notice_date": "2026-01-07",
        "processed_date": "2026-01-07",  # the date the state received it
        "effective_date": "2026-03-06",
        "company": "Avelo Airlines, Inc.",
        "layoff_closure": "Closure Permanent",
        "employees": 82,
        "address": "1740 Airport Blvd.",
        "industry": None,
        "city": "Wilmington",
        "region": None,
        "notice_ref": "202600001",
    }
    assert set(rows[0]) == {"state", *store.ROW_FIELDS, *store.EXTRA_FIELDS, "notice_ref"}


def test_two_sites_under_one_number_are_one_notice() -> None:
    rows, _ = nc.load(None, FIXTURE)
    sites = [row for row in rows if row["notice_ref"] == "202600009"]
    assert [row["city"] for row in sites] == ["Gastonia", "Kings Mountain"]
    assert len({store.notice_key(row) for row in sites}) == 1
    assert len({store.row_key(row) for row in sites}) == 2


def test_a_site_outside_the_state_has_no_county() -> None:
    rows, _ = nc.load(None, FIXTURE)
    assert [row["county"] for row in rows if row["notice_ref"] == "202600004"] == [""]


def test_only_years_published_as_pages_are_read(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = serve(monkeypatch, [httpx.Response(200, content=FIXTURE.read_bytes())] * 2)
    rows, origin = nc.load()
    year = dt.datetime.now(dt.UTC).year
    wanted = [y for y in (year, year - 1) if y >= nc.FIRST_YEAR]
    assert asked == [nc.LIST.format(year=y) for y in wanted]
    assert origin == asked[0] and len(rows) == 7 * len(wanted)


def test_a_year_without_a_page_is_passed_over(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(nc, "_years", lambda: [2027, 2026])
    serve(monkeypatch, [httpx.Response(404), httpx.Response(200, content=FIXTURE.read_bytes())])
    rows, origin = nc.load()
    assert len(rows) == 7 and origin == nc.LIST.format(year=2026)


def test_no_page_at_all_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(nc, "_years", lambda: [2027, 2026])
    serve(monkeypatch, [httpx.Response(404), httpx.Response(404)])
    with pytest.raises(ValueError, match="No WARN summary list"):
        nc.load()


def test_a_page_without_the_table_is_refused() -> None:
    with pytest.raises(ValueError, match="No table"):
        nc.parse("<html><body>Not found</body></html>")


@pytest.mark.live
def test_live_north_carolina_list_answers() -> None:
    rows, _ = nc.load()
    assert len(rows) > 20
    assert all(row["state"] == "NC" and row["notice_ref"] for row in rows)
