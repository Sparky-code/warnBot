from __future__ import annotations

import datetime as dt
import io
from pathlib import Path
from typing import Any

import httpx
import pytest
from openpyxl import Workbook

from warnbot import fetch, store
from warnbot.sources import ky

# Cut from the files a GitHub runner fetched on 2026-12-13, cells as they were: eleven
# rows of this year's CSV (four of them notices of December 2025 that the workbook has
# too), and of the prior years' workbook thirteen rows of 2025, three each of 2024 and
# 2023, and the 2019 row with serial-number dates. The workbook is saved anew, so the
# file's own properties (staff names) are not in it.
FIXTURES = Path(__file__).parent / "fixtures" / "ky"
CSV = FIXTURES / "warn-report.csv"
WORKBOOK = FIXTURES / "prior-year-warn-notices.xlsx"
PAGE = FIXTURES / "news.html"  # the news page, cut down to its WARN links
CSV_URL = "https://kcc.ky.gov/WARN%20notices/WARN%20Notices%202026/WARN%20Report%2012092026.csv"
BOOK_URL = (
    "https://kcc.ky.gov/WARN%20notices/WARN%20Notices%202026/Prior%20Year%20Warn%20Notices.xlsx"
)

CSV_HEADER = (
    "Date Received,Workforce Board,County,Company: Company Name,NAICS,"
    "Number of Employees Affected,Closure or Layoff?,Projected Date,Trade,"
    "Type of Employees Affected,Notice Type,Notice URL,Notice: Notice Number"
)
BOOK_HEADER = [
    "Date Received",
    "Region",
    None,
    "Company Name",
    "NAICS Code",
    "Employees",
    "Closure or Layoff?",
    "Projected Date",
]


def workbook(sheets: dict[str, list[list[Any]]]) -> bytes:
    book = Workbook()
    book.remove(book.worksheets[0])
    for title, rows in sheets.items():
        sheet = book.create_sheet(title)
        for row in rows:
            sheet.append(row)
    data = io.BytesIO()
    book.save(data)
    return data.getvalue()


def current() -> list[dict[str, Any]]:
    return ky.parse_csv(CSV.read_bytes())


def prior() -> list[dict[str, Any]]:
    return ky.parse_workbook(WORKBOOK.read_bytes())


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
    monkeypatch.setattr(ky, "DELAY", 0)
    monkeypatch.setattr(ky, "_since", lambda: dt.date(2025, 1, 1))
    return asked


def test_kentucky_csv_rows_become_rows() -> None:
    loaded, origin = ky.load(None, CSV)
    assert origin == str(CSV)
    assert len(loaded) == 11
    assert loaded[0] == {
        "state": "KY",
        "county": "Christian County",
        "notice_date": "2026-12-03",
        "processed_date": None,
        "effective_date": "2027-03-01",
        "company": "Amentum Services, Inc.",
        "layoff_closure": "Layoff",
        "employees": 69,
        "address": "",
        "industry": None,
        "city": None,
        "region": "Western Kentucky",
        "notice_ref": "Amentum Services, Inc. | 2026-12-03",
    }
    assert set(loaded[0]) == {"state", *store.ROW_FIELDS, *store.EXTRA_FIELDS, "notice_ref"}


def test_kentucky_workbook_rows_become_rows() -> None:
    loaded, origin = ky.load(None, WORKBOOK)
    assert origin == str(WORKBOOK)
    assert len(loaded) == 20
    assert loaded[5] == {
        "state": "KY",
        "county": "Jefferson County",  # "Jefferson  ", under an unnamed column
        "notice_date": "2025-11-14",
        "processed_date": None,
        "effective_date": "2026-01-15",
        "company": "International Paper-Louisville",
        "layoff_closure": "Closure",
        "employees": 93,
        "address": "",
        "industry": "NAICS 322120",
        "city": None,
        "region": "Kentuckiana Works",
        "notice_ref": "International Paper-Louisville | 2025-11-14",
    }
    [led] = [r for r in loaded if r["company"] == "LED VANCE LLC"]  # 43490 and 43735
    assert (led["notice_date"], led["effective_date"]) == ("2019-01-25", "2019-09-27")
    [rail] = [r for r in loaded if r["company"] == "Rail Crew Xpress"]  # date cells
    assert (rail["notice_date"], rail["county"], rail["industry"]) == (
        "2023-01-11",
        "Statewide",
        "NAICS 485320",
    )


def test_only_recent_rows_and_sheets_are_read_when_asked() -> None:
    since = dt.date(2025, 1, 1)
    assert len(ky.parse_csv(CSV.read_bytes(), since)) == 11
    recent = ky.parse_workbook(WORKBOOK.read_bytes(), since)
    assert len(recent) == 13
    assert min(r["notice_date"] for r in recent) == "2025-01-03"
    assert len(ky.parse_csv(CSV.read_bytes(), dt.date(2026, 1, 1))) == 7
    # A year's sheet before `since` is not read at all, so its bad rows are not seen.
    data = workbook(
        {
            "2025": [BOOK_HEADER, ["1/2/2025", "Bluegrass", "Fayette", "Acme", "1", 5]],
            "2024": [BOOK_HEADER, ["soon", "Bluegrass", "Fayette", "Bolt", "1", 5]],
        }
    )
    assert [r["company"] for r in ky.parse_workbook(data, since)] == ["Acme"]
    assert [r["company"] for r in ky.parse_workbook(data)] == ["Acme"]


def test_a_notice_in_both_files_is_read_from_the_csv_once() -> None:
    rows = ky.merge(current(), prior())
    assert len(rows) == 11 + 20 - 4
    blue = [r for r in rows if r["company"] == "Blue Oval SK Group/Battery Plant"]
    assert [r["effective_date"] for r in blue] == ["2026-03-31"]  # the workbook says 2/14/2026
    # The same notice reads the same from either file, so it keeps its key when it moves.
    for company in ("Battelle Memorial Institute E3", "PARSONS CORPORATION", "Thyssenkrupp"):
        [csv_row] = [r for r in current() if r["company"] == company]
        [book_row] = [
            r
            for r in prior()
            if r["company"] == company and r["notice_date"] == csv_row["notice_date"]
        ]
        assert store.row_key(csv_row) == store.row_key(book_row)


def test_a_filing_is_the_company_and_the_date_received() -> None:
    rndc = [r for r in current() if r["company"] == "RNDC of Kentucky, LLC"]  # Notice 2844, 2845
    assert sorted(r["employees"] for r in rndc) == [7, 206]
    assert len({store.notice_key(r) for r in rndc}) == 1
    assert len({store.row_key(r) for r in rndc}) == 2
    battelle = [r for r in prior() if r["company"] == "Battelle Memorial Institute E3"]
    assert len({store.notice_key(r) for r in battelle}) == 2


def test_counties_are_read_alike_from_both_files() -> None:
    assert ky._county("Jefferson County - Louisville") == "Jefferson County"
    assert ky._county("Jefferson  ") == "Jefferson County"
    assert ky._county("McCracken") == "McCracken County"
    assert ky._county("Out of the State County") == ""
    assert ky._county("Out of the State ") == ""
    assert ky._county("Out of State") == ""
    assert ky._county("Statewide") == "Statewide"
    assert len(ky.COUNTIES) == 120
    counties = {r["company"]: r["county"] for r in current()}
    assert counties["Wellpath Corporate Office"] == ""
    assert counties["RNDC of Kentucky, LLC"] == "Jefferson County"


def test_empty_cells_are_none() -> None:
    by_company = {r["company"]: r for r in current()}
    assert by_company["Wellpath Corporate Office"]["layoff_closure"] == ""
    assert by_company["80 Acres Farm"]["industry"] == "NAICS 11141"
    kellanova = [r for r in prior() if r["company"].startswith("Kellanova")]
    assert sorted(r["employees"] or 0 for r in kellanova) == [0, 300]
    assert ky._naics(dt.datetime(2483, 6, 24)) is None  # the 2017 sheet's NAICS column
    assert [ky._int(v) for v in ("1,514", 12.0, 12.5, True, None, "")] == [
        1514,
        12,
        None,
        None,
        None,
        None,
    ]


def test_the_csv_is_read_whatever_its_encoding() -> None:
    line = "12/3/2026,Bluegrass,Fayette,Café Lexington,722511,60,Closure,3/1/2027"
    for data in (
        f"{CSV_HEADER}\r\n{line}\r\n".encode("utf-8-sig"),
        f"{CSV_HEADER}\r\n{line}\r\n".encode("cp1252"),
    ):
        [row] = ky.parse_csv(data)
        assert (row["company"], row["county"]) == ("Café Lexington", "Fayette County")


def test_a_row_without_a_readable_date_is_skipped(caplog: pytest.LogCaptureFixture) -> None:
    data = f"{CSV_HEADER}\nsoon,Bluegrass,Fayette,Acme,1,5\n2/3/2026,Bluegrass,Fayette,Bolt,1,5\n"
    with caplog.at_level("WARNING", logger="warnbot.sources.ky"):
        [row] = ky.parse_csv(data.encode())
    assert row["company"] == "Bolt" and "Acme" in caplog.text


def test_kentucky_refuses_what_is_not_the_list(caplog: pytest.LogCaptureFixture) -> None:
    with pytest.raises(ValueError, match="Not a CSV"):
        ky.parse_csv(b"<!DOCTYPE html><html><body>Sorry</body></html>")
    with pytest.raises(ValueError, match="No 'Date Received'"):
        ky.parse_csv(b"Date,Company\n1/2/2026,Acme\n")
    with pytest.raises(ValueError, match="Not a workbook"):
        ky.parse_workbook(b"<html></html>")
    with pytest.raises(ValueError, match="No sheet"):
        ky.parse_workbook(workbook({"Sheet1": [["Date", "Company"]]}))
    with caplog.at_level("WARNING", logger="warnbot.sources.ky"):
        [row] = ky.parse_csv(f"{CSV_HEADER},Contact\n1/2/2026,,,Acme\n".encode())
    assert row["notice_date"] == "2026-01-02" and "contact" in caplog.text


def test_both_links_are_taken_from_the_page() -> None:
    assert ky.find(PAGE.read_text(encoding="utf-8")) == (CSV_URL, BOOK_URL)
    renamed = (
        '<a href="/WARN%20notices/2027/WARN%20Report%2001052027.csv">WARN Notice Report</a>'
        '<a href="/WARN%20notices/2027/Older%20WARN%20Notices.xlsx">Prior Years WARN Notices</a>'
    )
    assert ky.find(renamed) == (
        "https://kcc.ky.gov/WARN%20notices/2027/WARN%20Report%2001052027.csv",
        "https://kcc.ky.gov/WARN%20notices/2027/Older%20WARN%20Notices.xlsx",
    )
    with pytest.raises(ValueError, match="prior years' workbook"):
        ky.find('<a href="/w/WARN.csv">WARN</a><a href="/w/WARN%202016.xlsx">Archived WARN</a>')
    with pytest.raises(ValueError, match="this year's CSV"):
        ky.find('<a href="/w/rates.csv">Rates</a><a href="/w/prior.xlsx">Prior WARN</a>')
    with pytest.raises(ValueError, match="leads off the agency's site"):
        ky.find('<a href="https://example.com/WARN.csv">WARN</a><a href="/p.xlsx">Prior WARN</a>')


def test_the_page_is_read_and_then_both_files(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = serve(
        monkeypatch,
        [
            httpx.Response(200, content=PAGE.read_bytes()),
            httpx.Response(200, content=CSV.read_bytes()),
            httpx.Response(200, content=WORKBOOK.read_bytes()),
        ],
    )
    loaded, origin = ky.load()
    assert origin == f"{CSV_URL} and {BOOK_URL}"
    assert len(loaded) == 11 + 13 - 4
    assert [(r.method, str(r.url)) for r in asked] == [
        ("GET", ky.PAGE),
        ("GET", CSV_URL),
        ("GET", BOOK_URL),
    ]
    assert all(r.headers["User-Agent"] == fetch.USER_AGENT for r in asked)
    assert asked[0].headers["Accept"] == "text/html"
    assert asked[1].headers["Accept"].startswith("text/csv")
    assert asked[2].headers["Accept"].startswith(ky.XLSX)


def test_a_given_address_is_one_of_the_files(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = serve(monkeypatch, [httpx.Response(200, content=CSV.read_bytes())])
    loaded, origin = ky.load(CSV_URL)
    assert [str(r.url) for r in asked] == [origin] == [CSV_URL]
    assert len(loaded) == 11


def test_a_refusal_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = serve(
        monkeypatch,
        [httpx.Response(200, content=PAGE.read_bytes()), httpx.Response(403, content=b"")],
    )
    with pytest.raises(httpx.HTTPStatusError):
        ky.load()
    assert len(asked) == 2


@pytest.mark.live
def test_kentucky_notices_load() -> None:
    loaded, origin = ky.load()
    assert origin.startswith("https://kcc.ky.gov/") and ".csv and " in origin
    assert loaded
    assert all(r["state"] == "KY" and r["company"] and r["notice_date"] for r in loaded)
    assert min(r["notice_date"] for r in loaded) >= ky._since().isoformat()
