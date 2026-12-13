from __future__ import annotations

import datetime as dt
import time
from pathlib import Path

import httpx
import pytest

from warnbot import store
from warnbot.sources import dc

# The 2026 and 2025 pages as fetched by warnBot on 2026-12-12, cut down to
# the table and nine and eleven of its records.
FIXTURES = Path(__file__).parent / "fixtures" / "dc"
Y2026 = FIXTURES / "warn-2026.html"
Y2025 = FIXTURES / "warn-2025.html"


def serve(monkeypatch: pytest.MonkeyPatch, answers: list[httpx.Response]) -> list[str]:
    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        return answers[len(asked) - 1]

    real = httpx.Client

    def client(**kwargs: object) -> httpx.Client:
        return real(transport=httpx.MockTransport(handler), **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(httpx, "Client", client)
    monkeypatch.setattr(dc, "DELAY", 0)
    return asked


def by_company(path: Path) -> dict[str, dict[str, object]]:
    return {f"{row['company']} {row['notice_date']}": row for row in dc.load(None, path)[0]}


def test_district_records_become_rows() -> None:
    rows, origin = dc.load(None, Y2026)
    assert origin == str(Y2026)
    assert len(rows) == 9
    assert rows[0] == {
        "state": "DC",
        "county": "",
        "notice_date": "2026-02-02",
        "processed_date": None,
        "effective_date": "2026-06-30",
        "company": "Elior North America",
        "layoff_closure": "Layoff",
        "employees": 76,
        "address": "",
        "industry": None,
        "city": None,
        "region": None,
        "notice_ref": "Elior North America | 2026-02-02",
    }
    assert set(rows[0]) == {"state", *store.ROW_FIELDS, *store.EXTRA_FIELDS, "notice_ref"}


def test_records_in_either_markup_are_read() -> None:
    # 2026's first records are <th> cells in the table's head, its last <td> in the body;
    # 2025's heading is wrapped in a paragraph.
    rows, _ = dc.load(None, Y2026)
    assert rows[-1]["company"] == "Weil, Gotshal@ Manges, LLP"
    assert rows[-1]["layoff_closure"] == "Permanent Closure"
    assert rows[-1]["effective_date"] == "2027-02-04"
    rows, _ = dc.load(None, Y2025)
    assert len(rows) == 11
    assert rows[-1]["company"] == "RATP DEV and Midtown Group"
    assert all(row["notice_date"] and row["company"] for row in rows)


def test_numbers_and_what_stands_in_for_them() -> None:
    rows = by_company(Y2026)
    assert rows["Medical Facility Associates 2026-07-08"]["employees"] == 1270
    assert rows["Democratic Nation Committee 2026-09-14"]["employees"] is None  # "TBD"


def test_a_range_of_effective_dates_keeps_its_beginning() -> None:
    rows = by_company(Y2026)
    assert rows["Albertson's/Safeway 2026-03-13"]["effective_date"] is None  # "TBD"
    assert rows["Noblis 2026-04-22"]["effective_date"] == "2026-05-19"  # "May 19 - June 2, 2026"
    assert rows["Elevance Health 2026-07-27"]["effective_date"] == "2026-10-02"
    rows = by_company(Y2025)
    # "Various Dates through September 30, 2025" names only the last day.
    assert rows["United Medical Center 2025-02-20"]["effective_date"] is None
    # "February 28 and March 7 & 14, 2025", "June 24,2025"
    assert rows["Save the Children 2025-03-13"]["effective_date"] == "2025-02-28"
    assert rows["Pact 2025-05-13"]["effective_date"] == "2025-06-24"


@pytest.mark.parametrize(
    ("text", "date"),
    [
        ("February 2, 2026", "2026-02-02"),
        ("September 11 - 23, 2026", "2026-09-11"),
        ("May 9 through September 30, 2025", "2025-05-09"),
        ("December 15 - January 9, 2027", "2026-12-15"),  # over the new year
        ("September 30 through September 28, 2025", "2025-09-30"),  # as typed
        ("Sept. 3, 2026", "2026-09-03"),
        ("Various Dates through November2, 2025", None),
        ("February 30, 2026", None),
        ("March 2026", None),
        ("TBD", None),
        ("", None),
    ],
)
def test_dates(text: str, date: str | None) -> None:
    assert dc._date(text) == date


def test_an_amendment_filed_later_is_a_notice_of_its_own() -> None:
    rows, _ = dc.load(None, Y2025)
    amended = [row for row in rows if "amended" in row["layoff_closure"]]
    assert [(row["notice_date"], row["employees"]) for row in amended] == [
        ("2025-04-14", 45),
        ("2025-04-25", 63),
    ]
    assert {row["layoff_closure"] for row in amended} == {"Layoff (amended)"}
    assert len({store.notice_key(row) for row in amended}) == 2


def test_an_amendment_filed_the_same_day_stays_in_its_notice() -> None:
    page = Y2025.read_text(encoding="utf-8").replace("April 25, 2025", "April 14, 2025")
    amended = [row for row in dc.parse(page) if "amended" in row["layoff_closure"]]
    assert len(amended) == 2
    assert len({store.notice_key(row) for row in amended}) == 1
    assert len({store.row_key(row) for row in amended}) == 2


def test_a_notice_date_is_kept_as_typed() -> None:
    # Listed between 14 and 28 March 2025 as "March 24, 2024".
    assert "National Democratic Institute 2024-03-24" in by_company(Y2025)


def test_a_corrected_heading_is_still_read() -> None:
    page = Y2026.read_text(encoding="utf-8").replace("Number toEmployees", "Number of Employees")
    assert dc.parse(page) == dc.load(None, Y2026)[0]


def test_this_year_and_last_are_read(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = serve(
        monkeypatch,
        [
            httpx.Response(200, content=Y2026.read_bytes()),
            httpx.Response(200, content=Y2025.read_bytes()),
        ],
    )
    rows, origin = dc.load()
    year = dt.datetime.now(dt.UTC).year
    assert asked == [dc.LIST.format(year=year), dc.LIST.format(year=year - 1)]
    assert origin == asked[0] and len(rows) == 9 + 11


def test_the_two_requests_are_spaced(monkeypatch: pytest.MonkeyPatch) -> None:
    serve(monkeypatch, [httpx.Response(200, content=Y2026.read_bytes())] * 2)
    waits: list[float] = []
    monkeypatch.setattr(dc, "DELAY", 1)
    monkeypatch.setattr(time, "sleep", waits.append)
    dc.load()
    assert waits == [1]


def test_a_year_without_a_page_is_passed_over(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(dc, "_years", lambda: [2027, 2026])
    serve(monkeypatch, [httpx.Response(404), httpx.Response(200, content=Y2026.read_bytes())])
    rows, origin = dc.load()
    assert len(rows) == 9 and origin == dc.LIST.format(year=2026)


def test_no_page_at_all_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(dc, "_years", lambda: [2027, 2026])
    serve(monkeypatch, [httpx.Response(404), httpx.Response(404)])
    with pytest.raises(ValueError, match="No WARN notifications page"):
        dc.load()


def test_a_refusal_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    serve(monkeypatch, [httpx.Response(403)])
    with pytest.raises(httpx.HTTPStatusError):
        dc.load()


def test_an_address_without_a_year_is_read_once(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = serve(monkeypatch, [httpx.Response(200, content=Y2025.read_bytes())])
    rows, origin = dc.load("https://does.dc.gov/page/some-other-year")
    assert asked == [origin] and len(rows) == 11


def test_a_page_without_the_table_is_refused() -> None:
    with pytest.raises(ValueError, match="No table"):
        dc.parse("<html><body>Not found</body></html>")


@pytest.mark.live
def test_live_district_pages_answer() -> None:
    rows, _ = dc.load()
    assert len(rows) > 10
    assert all(row["state"] == "DC" and row["notice_ref"] for row in rows)
