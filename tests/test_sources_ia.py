from __future__ import annotations

import datetime as dt
import io
from pathlib import Path
from typing import Any

import httpx
import pytest
from openpyxl import Workbook

from warnbot import fetch, store
from warnbot.sources import ia

# Rows cut from the agency's workbook as read on 2026-12-12, cells as they were: the 2026,
# 2025 and 2024 sheets, each with its title row, header and a few rows, and the hidden
# "Sheet2". Saved anew, so the file's own properties (staff names) are not in it.
FIXTURES = Path(__file__).parent / "fixtures" / "ia"
FIXTURE = FIXTURES / "warn-log.xlsx"
PAGE = FIXTURES / "warn.html"  # the WARN page, cut down to its link to the workbook
WORKBOOK = "https://workforce.iowa.gov/media/1190/download?inline"

HEADER = [
    "Company",
    "Address ",
    "City",
    "County",
    "St",
    "ZIP",
    "Notice Type",
    "Emp #",
    "Notice Date",
    "Layoff Date",
    "Local Workforce Area",
    "Industry",
]


def workbook(sheets: dict[str, list[list[Any]]]) -> bytes:
    book = Workbook()
    book.remove(book.active)  # type: ignore[arg-type]
    for title, rows in sheets.items():
        sheet = book.create_sheet(title)
        for row in rows:
            sheet.append(row)
    data = io.BytesIO()
    book.save(data)
    return data.getvalue()


def acme(notice_date: Any, company: str = "Acme") -> list[Any]:
    return [company, "1 Main St", "Ames", "Story", "IA", 50010, "Closing", 60, notice_date, None]


def rows() -> list[dict[str, Any]]:
    return ia.load(None, FIXTURE)[0]


def find(company: str, date: str = "") -> list[dict[str, Any]]:
    return [r for r in rows() if r["company"] == company and r["notice_date"].startswith(date)]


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
    monkeypatch.setattr(ia, "DELAY", 0)
    return asked


def test_iowa_rows_become_rows() -> None:
    loaded, origin = ia.load(None, FIXTURE)
    assert origin == str(FIXTURE)
    assert len(loaded) == 29
    assert loaded[0] == {
        "state": "IA",
        "county": "Des Moines County",
        "notice_date": "2026-01-20",
        "processed_date": None,
        "effective_date": "2026-03-02",
        "company": "CNH Industrial America LLC",  # typed with a space after it
        "layoff_closure": "Closing",
        "employees": 7,
        "address": "1930 Des Moines Ave",
        "industry": "Manufacturing",
        "city": "Burlington",
        "region": "Mississippi Valley",
        "notice_ref": "CNH Industrial America LLC | 2026-01-20",
    }
    assert set(loaded[0]) == {"state", *store.ROW_FIELDS, *store.EXTRA_FIELDS, "notice_ref"}


def test_every_year_sheet_of_a_saved_workbook_is_read_and_sheet2_is_not() -> None:
    assert sorted({r["notice_date"][:4] for r in rows()}) == ["2024", "2025", "2026"]
    # Sheet2 has no header; its Smithfield row is in no year's sheet of the fixture.
    assert not find("Smithfield Packaged Meats Corp")


def test_only_recent_sheets_are_read_when_asked() -> None:
    recent = ia.parse(FIXTURE.read_bytes(), dt.date(2025, 1, 1))
    assert sorted({r["notice_date"][:4] for r in recent}) == ["2025", "2026"]
    assert len(recent) == 26
    assert len(ia.parse(FIXTURE.read_bytes(), dt.date(2026, 1, 1))) == 16


def test_a_notice_date_typed_as_text_reads_like_a_date_cell() -> None:
    [collis] = find("Collis, LLC")  # "01/20/2026" among date cells
    assert collis["notice_date"] == "2026-01-20"
    [deere] = find("John Deere Ottumwa Works")  # "01/06/2025"; the 2025 header differs too
    assert (deere["notice_date"], deere["address"]) == ("2025-01-06", "928 E Vine St")
    [ies] = find("IES Communications, LLC")
    assert ies["notice_date"] == "2025-02-10"  # "2/10/2025"
    assert ia._date("13/45/2025") is None
    assert ia._date(None) is None


def test_stray_spaces_are_trimmed() -> None:
    [whirlpool] = find("Whirlpool Corporation")  # "Amana ", "Iowa ", "IA ", "Mass Layoff "
    assert (whirlpool["city"], whirlpool["county"], whirlpool["layoff_closure"]) == (
        "Amana",
        "Iowa County",
        "Mass Layoff",
    )
    stores = find("Appliance Plus Cellular Inc")  # one typed with a space after it
    assert [(r["city"], r["address"], r["employees"]) for r in stores] == [
        ("Oelwein", "200 1st Ave SE", 4),
        ("Independence", "1200 3rd Ave SE", 5),
        ("West Union", "113 East Bradford St", 4),
    ]


def test_the_sites_and_stages_of_one_filing_are_one_notice() -> None:
    staged = find("CNH Industrial America LLC", "2026-01-20")
    assert [(r["effective_date"], r["employees"]) for r in staged] == [
        ("2026-03-02", 7),
        ("2026-04-01", 4),
        ("2026-04-02", 52),
    ]
    assert len({store.notice_key(r) for r in staged}) == 1
    assert len({store.row_key(r) for r in staged}) == 3
    stores = find("Appliance Plus Cellular Inc")
    assert len({store.notice_key(r) for r in stores}) == 1
    assert len({store.row_key(r) for r in stores}) == 3


def test_an_amendment_is_a_further_notice_with_its_own_date() -> None:
    cnh = find("CNH Industrial America LLC")
    amended = [r for r in cnh if r["notice_date"] == "2026-02-27"]
    assert {r["layoff_closure"] for r in amended} == {"Amendment - Change in Number"}
    assert [r["employees"] for r in amended] == [4, 47]
    assert len({store.notice_key(r) for r in cnh}) == 2
    wells = {r["notice_date"]: (r["layoff_closure"], r["employees"]) for r in find("Wells Fargo")}
    assert wells == {
        "2026-01-20": ("Mass Layoff", 33),
        "2026-02-17": ("Mass Layoff - Additional Employees", 2),
        "2026-03-03": ("Amendment - Additional Employees", 7),
        "2026-04-14": ("Amendment- Additional Employees", 25),  # as typed
        "2025-12-09": ("Amendment - Additional Employees", 25),
    }
    # Two amendments of one day are one notice; a change of date alone has the number 0.
    lennox = find("Lennox Industries")
    assert [r["employees"] for r in lennox] == [22, 49]
    assert len({store.notice_key(r) for r in lennox}) == 1
    cellular = find("United States Cellular Corporation", "2025-06-11")
    assert [(r["layoff_closure"], r["employees"]) for r in cellular] == [
        ("Amendment - Change in Date", 0)
    ] * 2


def test_a_row_in_two_sheets_is_one_row_in_the_store() -> None:
    rtx = find("RTX")  # the 2025 sheet ends with a row of the 2026 sheet
    assert [r["notice_date"] for r in rtx] == ["2026-08-25"] * 2
    assert len({store.row_key(r) for r in rtx}) == 1
    assert len({store.row_key(r) for r in rows()}) == 28


def test_a_county_is_completed_only_in_iowa() -> None:
    [dakota] = find("Accelerate360 Distribution, LLC - Dakota Merchandising Work")
    assert (dakota["county"], dakota["city"]) == ("Sioux Falls", "Lincoln")  # St is "SD"
    [unity] = find("UnityPoint Health")
    assert unity["county"] == "Pollk County"  # misspelt in the log
    assert ia._county("Polk County", "IA") == "Polk County"
    assert ia._county(None, "IA") == ""


def test_rows_without_a_company_or_a_readable_date_are_skipped(
    caplog: pytest.LogCaptureFixture,
) -> None:
    data = workbook(
        {
            "2026": [
                ["Iowa WARN Log", "Updated: 12-01-2026"],
                HEADER,
                acme(dt.datetime(2026, 5, 4)),
                acme("soon", "Bolt"),
                acme(dt.datetime(2026, 5, 6), " "),
                [None] * 12,
                acme("5/7/26", "Crate"),
            ]
        }
    )
    with caplog.at_level("WARNING", logger="warnbot.sources.ia"):
        loaded = ia.parse(data)
    assert [(r["company"], r["notice_date"]) for r in loaded] == [
        ("Acme", "2026-05-04"),
        ("Crate", "2026-05-07"),
    ]
    assert "Bolt" in caplog.text
    assert loaded[0]["effective_date"] is None and loaded[0]["industry"] is None


def test_a_row_older_than_asked_for_is_left_out() -> None:
    data = workbook({"2025": [HEADER, acme("12/30/2024"), acme("01/02/2025", "Bolt")]})
    assert [r["company"] for r in ia.parse(data, dt.date(2025, 1, 1))] == ["Bolt"]


def test_iowa_refuses_what_is_not_the_log(caplog: pytest.LogCaptureFixture) -> None:
    with pytest.raises(ValueError, match="Not a workbook"):
        ia.parse(b"<html><body>Just a moment...</body></html>")
    with pytest.raises(ValueError, match="No sheet of notices"):
        ia.parse(workbook({"Sheet2": [acme(dt.datetime(2026, 5, 4))]}))
    with pytest.raises(ValueError, match="for 2026 or later"):
        ia.parse(workbook({"2024": [HEADER, acme("1/2/2024")]}), dt.date(2026, 1, 1))
    with pytest.raises(ValueError, match="notice date"):
        ia.parse(workbook({"2026": [["Company", "City"], ["Acme", "Ames"]]}))
    extra = workbook({"2026": [[*HEADER, "Union"], [*acme("1/2/2026"), "Plains", "Retail", "No"]]})
    with caplog.at_level("WARNING", logger="warnbot.sources.ia"):
        [row] = ia.parse(extra)
    assert (row["region"], row["industry"]) == ("Plains", "Retail")
    assert "union" in caplog.text


def test_the_workbook_link_is_taken_from_the_page() -> None:
    assert ia.find(PAGE.read_text(encoding="utf-8")) == WORKBOOK
    moved = '<a href="/media/2044/download?inline"><h3>WARN Log (Microsoft Excel File)</h3></a>'
    assert ia.find(moved) == "https://workforce.iowa.gov/media/2044/download?inline"
    with pytest.raises(ValueError, match="No WARN Log link"):
        ia.find('<a href="/media/7/download">Employer handbook</a><a href="/notices">WARN Log</a>')
    with pytest.raises(ValueError, match="leads off the agency's site"):
        ia.find('<a href="https://example.com/media/7/download">WARN Log</a>')


def test_the_page_is_read_and_then_the_workbook_it_links(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = serve(
        monkeypatch,
        [
            httpx.Response(200, content=PAGE.read_bytes()),
            httpx.Response(200, content=FIXTURE.read_bytes()),
        ],
    )
    monkeypatch.setattr(ia, "_since", lambda: dt.date(2025, 1, 1))
    loaded, origin = ia.load()
    assert origin == WORKBOOK
    assert len(loaded) == 26  # the 2024 sheet is not read
    assert [(r.method, str(r.url)) for r in asked] == [("GET", ia.PAGE), ("GET", WORKBOOK)]
    assert all(r.headers["User-Agent"] == fetch.USER_AGENT for r in asked)
    assert asked[0].headers["Accept"] == "text/html"
    assert asked[1].headers["Accept"].startswith(ia.XLSX)


def test_a_given_address_is_the_workbook_itself(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = serve(monkeypatch, [httpx.Response(200, content=FIXTURE.read_bytes())])
    monkeypatch.setattr(ia, "_since", lambda: dt.date(2025, 1, 1))
    _, origin = ia.load("https://workforce.iowa.gov/media/2044/download")
    assert origin == "https://workforce.iowa.gov/media/2044/download"
    assert [str(r.url) for r in asked] == [origin]


def test_a_refusal_is_an_error_and_the_workbook_is_not_asked_for(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked = serve(monkeypatch, [httpx.Response(403, content=b"Forbidden")])
    with pytest.raises(httpx.HTTPStatusError):
        ia.load()
    assert len(asked) == 1


@pytest.mark.live
def test_iowa_log_loads() -> None:
    loaded, origin = ia.load()
    assert origin.startswith("https://workforce.iowa.gov/media/")
    assert len(loaded) > 100
    assert all(r["state"] == "IA" and r["company"] and r["notice_date"] for r in loaded)
    assert min(r["notice_date"] for r in loaded) >= ia._since().isoformat()
