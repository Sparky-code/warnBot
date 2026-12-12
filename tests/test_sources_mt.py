from __future__ import annotations

import datetime as dt
import io
from pathlib import Path
from typing import Any

import httpx
import pytest
from openpyxl import Workbook

from warnbot import fetch, store
from warnbot.sources import mt

# Rows cut from the department's workbook as read on 2026-12-12, cells as they were: the
# blocks for 2026 to 2021 with the blank rows between them, two rows of 2020 and the 2015
# block. Saved anew, so the file's own properties (staff names) are not in it.
FIXTURES = Path(__file__).parent / "fixtures" / "mt"
FIXTURE = FIXTURES / "warn-notices.xlsx"
PAGE = FIXTURES / "warn-notice-page.html"  # the WARN page, cut down to its link to the workbook
WORKBOOK = "https://wsd.dli.mt.gov/_docs/wioa/warn-notices-updated-november-2026.xlsx"

HEADER = [
    "Year",
    "Date of Notice",
    "Name of Company",
    "County",
    "Industry",
    "Date of Impact",
    "Number of Employees Affected",
]


def workbook(rows: list[list[Any]]) -> bytes:
    book = Workbook()
    sheet = book.active
    assert sheet is not None
    for row in rows:
        sheet.append(row)
    data = io.BytesIO()
    book.save(data)
    return data.getvalue()


def rows() -> list[dict[str, Any]]:
    return mt.load(None, FIXTURE)[0]


def find(company: str) -> list[dict[str, Any]]:
    return [r for r in rows() if r["company"] == company]


def serve(monkeypatch: pytest.MonkeyPatch, answers: list[httpx.Response]) -> list[httpx.Request]:
    """Answer each request with the next response; returns the requests as they arrive."""
    asked: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(request)
        return answers[len(asked) - 1]

    real = httpx.Client

    def client(**kwargs: object) -> httpx.Client:
        return real(transport=httpx.MockTransport(handler), **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(httpx, "Client", client)
    monkeypatch.setattr(mt, "DELAY", 0)
    return asked


def test_montana_rows_become_rows() -> None:
    loaded, origin = mt.load(None, FIXTURE)
    assert origin == str(FIXTURE)
    assert len(loaded) == 30
    assert loaded[0] == {
        "state": "MT",
        "county": "Yellowstone County",
        "notice_date": "2026-03-30",
        "processed_date": None,
        "effective_date": "2026-05-30",
        "company": "Wells Fargo & Company",
        "layoff_closure": "",
        "employees": 77,
        "address": "",
        "industry": "Banking",
        "city": None,
        "region": None,
        "notice_ref": "Wells Fargo & Company | 2026-03-30",
    }
    assert set(loaded[0]) == {"state", *store.ROW_FIELDS, *store.EXTRA_FIELDS, "notice_ref"}


def test_blank_rows_between_the_years_are_not_rows() -> None:
    assert all(r["company"] and r["notice_date"] for r in rows())
    assert sorted({r["notice_date"][:4] for r in rows()}, reverse=True) == [
        "2026",
        "2025",
        "2024",
        "2023",
        "2021",
        "2020",
        "2015",
    ]


def test_only_recent_rows_are_kept_when_asked() -> None:
    recent = mt.parse(FIXTURE.read_bytes(), dt.date(2025, 1, 1))
    assert len(recent) == 13
    assert min(r["notice_date"] for r in recent) == "2025-03-27"
    assert len(mt.parse(FIXTURE.read_bytes(), dt.date(2026, 1, 1))) == 4


def test_a_mistyped_year_takes_the_year_of_its_block() -> None:
    [exxon] = find("Exxon Mobile/Denbury Onshore LLC")  # "11/17/225" under 2025
    assert (exxon["notice_date"], exxon["effective_date"]) == ("2025-11-17", "2026-01-15")
    assert mt._date("11/17/225") is None
    assert mt._date("11/17/225", 2025) == "2025-11-17"
    assert mt._date("2/30/225", 2025) is None
    assert mt._date("3/4/25") == "2025-03-04"


def test_the_first_full_date_of_a_typed_date_of_impact_is_kept() -> None:
    [foods] = find("Gary & Leo's Fresh Foods")  # "5/22/2025, 5/29/2025, 6/5/2025"
    assert foods["effective_date"] == "2025-05-22"
    [pacific] = find("Pacific Source Health")  # "12/31/202": the year is not guessed here
    assert pacific["effective_date"] is None
    [ion] = find("ION Nutritional Labs")  # "Sept-April"
    assert (ion["effective_date"], ion["employees"]) == (None, 93)


def test_only_a_plain_number_affected_is_read() -> None:
    counts = {r["company"]: r["employees"] for r in rows()}
    assert counts["Sidney Sugars"] is None  # "up to 300"
    assert counts["American Nursery Services"] is None  # "Over 100"
    assert counts["Fidelity Exploration & Prod."] is None  # "MT # unknown"
    assert counts["Sibayne-Stillwater"] == 700
    assert [mt._int(v) for v in ("1,250", 12.0, 12.5, True, None)] == [1250, 12, None, None, None]


def test_a_montana_county_is_completed_and_anything_else_kept_as_typed() -> None:
    counties = {r["company"]: r["county"] for r in rows()}
    assert counties["University of Providence"] == "Cascade County"
    assert counties["George's Distributing"] == "Lewis & Clark County"
    assert counties["Block, Inc"] == ""  # "Unknown"
    assert counties["Gary & Leo's Fresh Foods"] == "Ravalli/Pondera/Hill"
    assert counties["Accelerate360 Distrubution"] == "Multiple"
    assert counties["Fidelity Exploration & Prod."] == "Multiple - Eastern MT"
    assert counties["ION Nutritional Labs"] == "Missoula CTY"
    assert len(mt.COUNTIES) == 56


def test_a_filing_is_the_company_and_the_notice_date() -> None:
    wells = find("Wells Fargo & Company")  # three notices in 2026
    assert [r["employees"] for r in wells] == [77, 16, 2]
    assert len({store.notice_key(r) for r in wells}) == 3
    # Two dates of impact in one notice are two rows of it.
    data = workbook(
        [
            HEADER,
            [2020, dt.datetime(2020, 12, 9), "Decker Coal", "Big Horn", "Mining", None, 76],
            [None, dt.datetime(2020, 12, 9), "Decker Coal", "Big Horn", "Mining", "2/1/2021", 59],
        ]
    )
    first, second = mt.parse(data)
    assert (first["county"], second["effective_date"]) == ("Big Horn County", "2021-02-01")
    assert store.notice_key(first) == store.notice_key(second)
    assert store.row_key(first) != store.row_key(second)


def test_a_row_without_a_readable_date_is_skipped(caplog: pytest.LogCaptureFixture) -> None:
    data = workbook(
        [
            HEADER,
            [2026, "soon", "Acme", "Park", "Retail", None, 60],
            [None, None, None, None, None, None, None],
            [None, dt.datetime(2026, 2, 3), "Bolt", "Park", "Retail", None, 61],
        ]
    )
    with caplog.at_level("WARNING", logger="warnbot.sources.mt"):
        [row] = mt.parse(data)
    assert (row["company"], row["county"]) == ("Bolt", "Park County")
    assert "Acme" in caplog.text


def test_montana_refuses_what_is_not_the_list(caplog: pytest.LogCaptureFixture) -> None:
    with pytest.raises(ValueError, match="Not a workbook"):
        mt.parse(b"<html><body>Not Acceptable</body></html>")
    with pytest.raises(ValueError, match="'date of notice'"):
        mt.parse(workbook([["Year", "Company"], [2026, "Acme"]]))
    extra = workbook([[*HEADER, "Union"], [2026, "1/2/2026", "Acme", "Hill", "Retail", None, 5, 1]])
    with caplog.at_level("WARNING", logger="warnbot.sources.mt"):
        [row] = mt.parse(extra)
    assert row["notice_date"] == "2026-01-02" and "union" in caplog.text


def test_the_workbook_link_is_taken_from_the_page() -> None:
    assert mt.find(PAGE.read_text(encoding="utf-8")) == WORKBOOK
    renamed = '<a href="/_docs/wioa/warn-notices-updated-january-2027.xlsx">WARN Notices</a>'
    assert mt.find(renamed) == (
        "https://wsd.dli.mt.gov/_docs/wioa/warn-notices-updated-january-2027.xlsx"
    )
    with pytest.raises(ValueError, match="No link to a workbook"):
        mt.find('<a href="/_docs/wioa/rates.xlsx">Rates</a><a href="/warn.pdf">WARN</a>')
    with pytest.raises(ValueError, match="leads off the agency's site"):
        mt.find('<a href="https://example.com/warn.xlsx">WARN Notices</a>')


def test_the_page_is_read_and_then_the_workbook_it_links(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = serve(
        monkeypatch,
        [
            httpx.Response(200, content=PAGE.read_bytes()),
            httpx.Response(200, content=FIXTURE.read_bytes()),
        ],
    )
    monkeypatch.setattr(mt, "_since", lambda: dt.date(2025, 1, 1))
    loaded, origin = mt.load()
    assert origin == WORKBOOK
    assert len(loaded) == 13
    assert [(r.method, str(r.url)) for r in asked] == [("GET", mt.PAGE), ("GET", WORKBOOK)]
    assert all(r.headers["User-Agent"] == fetch.USER_AGENT for r in asked)
    assert asked[0].headers["Accept"] == "text/html"
    # The host answers 406 unless the workbook is asked for as a spreadsheet.
    assert asked[1].headers["Accept"].startswith(mt.XLSX)


def test_a_given_address_is_the_workbook_itself(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = serve(monkeypatch, [httpx.Response(200, content=FIXTURE.read_bytes())])
    _, origin = mt.load("https://wsd.dli.mt.gov/_docs/wioa/warn.xlsx")
    assert [str(r.url) for r in asked] == [origin]


def test_a_refusal_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = serve(
        monkeypatch,
        [httpx.Response(200, content=PAGE.read_bytes()), httpx.Response(406, content=b"")],
    )
    with pytest.raises(httpx.HTTPStatusError):
        mt.load()
    assert len(asked) == 2


@pytest.mark.live
def test_montana_list_loads() -> None:
    loaded, origin = mt.load()
    assert origin.startswith("https://wsd.dli.mt.gov/") and origin.endswith(".xlsx")
    assert loaded
    assert all(r["state"] == "MT" and r["company"] and r["notice_date"] for r in loaded)
    assert min(r["notice_date"] for r in loaded) >= mt._since().isoformat()
