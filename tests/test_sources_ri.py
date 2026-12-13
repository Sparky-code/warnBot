from __future__ import annotations

import datetime as dt
import io
from pathlib import Path
from typing import Any

import httpx
import pytest
from openpyxl import Workbook

from warnbot import fetch, store
from warnbot.sources import ri

# Rows cut from the department's workbook as a GitHub runner fetched it on 2026-12-13,
# cells as they were: every row of 2026 and 2025, eight of 2024 and six of "Previous
# Years", under each sheet's own title and header. Saved anew, so the file's own
# properties (staff names) are not in it; the union columns are left as they were in
# the rows kept, none of which names a person.
FIXTURES = Path(__file__).parent / "fixtures" / "ri"
FIXTURE = FIXTURES / "warn-report.xlsx"
PAGE = FIXTURES / "warn.html"  # the WARN page, cut down to its section with the link
WORKBOOK = "https://dlt.ri.gov/sites/g/files/xkgbur571/files/2026-10/Warn%20Report%20%281%29.xlsx"

HEADER = [
    "WARN Date",
    "Date Received",
    "Company Name ",
    "Location of Layoffs",
    "Number Affected",
    "Effective Date",
    "Closing Yes/No",
    "Union Yes/No",
    "Union Address",
]


def workbook(sheets: dict[str, list[list[Any]]]) -> bytes:
    book = Workbook()
    book.remove(book.worksheets[0])
    for title, rows in sheets.items():
        sheet = book.create_sheet(title)
        sheet.append(["Rhode Island WARN Report"])
        sheet.append([])
        sheet.append([])
        for row in rows:
            sheet.append(row)
    data = io.BytesIO()
    book.save(data)
    return data.getvalue()


def rows() -> list[dict[str, Any]]:
    return ri.load(None, FIXTURE)[0]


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
    monkeypatch.setattr(ri, "DELAY", 0)
    return asked


def test_rhode_island_rows_become_rows() -> None:
    loaded, origin = ri.load(None, FIXTURE)
    assert origin == str(FIXTURE)
    assert len(loaded) == 26
    assert loaded[4] == {
        "state": "RI",
        "county": "",
        "notice_date": "2026-03-26",
        "processed_date": "2026-03-31",
        "effective_date": "2026-05-25",
        "company": "Allied Group, LLC",
        "layoff_closure": "Closure",
        "employees": 154,
        "address": "",
        "industry": None,
        "city": "Cumberland",
        "region": None,
        "notice_ref": "Allied Group, LLC | 2026-03-26",
    }
    assert set(loaded[0]) == {"state", *store.ROW_FIELDS, *store.EXTRA_FIELDS, "notice_ref"}
    assert len({store.notice_key(r) for r in loaded}) == 26


def test_only_recent_rows_are_kept_when_asked() -> None:
    recent = ri.parse(FIXTURE.read_bytes(), dt.date(2025, 1, 1))
    assert len(recent) == 12
    assert min(r["notice_date"] for r in recent) == "2025-02-04"
    assert len(ri.parse(FIXTURE.read_bytes(), dt.date(2026, 1, 1))) == 7


def test_older_year_sheets_are_not_read_when_asked(caplog: pytest.LogCaptureFixture) -> None:
    data = workbook(
        {
            "2026": [HEADER, [dt.datetime(2026, 2, 3), None, "Acme", "Warwick", 60]],
            "2024": [HEADER, ["soon", None, "Bolt", "Warwick", 61]],
        }
    )
    with caplog.at_level("WARNING", logger="warnbot.sources.ri"):
        [row] = ri.parse(data, dt.date(2025, 1, 1))
    assert row["company"] == "Acme" and not caplog.text
    with caplog.at_level("WARNING", logger="warnbot.sources.ri"):
        assert [r["company"] for r in ri.parse(data)] == ["Acme"]
    assert "Bolt" in caplog.text


def test_a_mistyped_warn_year_is_read_from_the_date_received() -> None:
    [asm] = find("ASM GLOBAL")  # "5/4/204", received 2024-05-09
    assert asm["notice_date"] == "2024-05-04"
    [matlet] = find("Matlet/Group")  # 2108-11-01, received 2018-10-09
    assert matlet["notice_date"] == "2018-11-01"
    assert ri._notice_date(dt.datetime(2027, 1, 4), "2026-12-30") == "2027-01-04"
    assert ri._notice_date("soon", "2026-12-30") is None


def test_the_first_full_date_of_a_typed_effective_date_is_kept() -> None:
    effective = {r["company"]: r["effective_date"] for r in rows()}
    assert effective["Allied Group, LLC"] == "2026-05-25"  # "5/25/26 - 6/6/26"
    assert effective["Riley Power Group"] == "2024-11-22"  # "11/22/24 (or within 14 days after)"
    assert effective["CVS Health"] == "2023-10-21"  # "10/21/23 & 12/30/23"


def test_the_number_affected_is_read_from_the_text_where_it_can_be() -> None:
    counts = {r["company"]: r["employees"] for r in rows()}
    assert counts["Endeavors"] == 3  # "3 RI-Based Employees"
    assert counts["Conduent"] == 1  # "1 (Remote worker)"
    assert counts["Ideal US Talent Systems Worker OpCo LLC"] == 2  # "9,891 ... (2 from RI)"
    assert counts["Hasbro, Inc."] is None  # "Up to 587 - Relocation offered"
    assert counts["UPS (updated from previous)"] == 16  # "16 (additional)"
    assert counts["CVS Health"] == 309  # "309 *updated 10/26/23"
    assert [ri._int(v) for v in ("1,029", 12.0, 12.5, True, None, "")] == [
        1029,
        12,
        None,
        None,
        None,
        None,
    ]


def test_a_rhode_island_town_is_the_city_and_anything_else_the_address() -> None:
    places = {r["company"]: (r["city"], r["address"]) for r in rows()}
    assert places["Hasbro, Inc."] == ("Pawtucket", "")  # "Pawtucket, RI"
    assert places["EaglePicher"] == ("East Greenwich", "")
    cvs = {r["notice_date"]: (r["city"], r["address"]) for r in find("CVS")}
    assert cvs["2025-02-04"] == ("Woonsocket", "")  # "Woonsocket "
    assert cvs["2024-10-06"] == (None, "Rhode Island")
    assert places["Endeavors"] == (None, "Texas")
    assert places["Ideal US Talent Systems Worker OpCo LLC"] == (None, "Minneapolis, MN")
    assert places["CVS Health"] == (None, "Cumberland/Woonsocket")
    [misspelt] = [r for r in find("UNFI") if r["notice_date"] == "2025-09-10"]
    assert (misspelt["city"], misspelt["address"]) == (None, "Lincon")
    assert len(ri.TOWNS) == 39


def test_closing_is_the_type_and_cells_are_trimmed() -> None:
    kinds = {r["company"]: r["layoff_closure"] for r in rows()}
    assert kinds["Hasbro, Inc."] == "Closure"  # "Yes - HQ Relocating"
    assert kinds["Vertex Pharmaceuticals"] == "Layoff"
    assert kinds["Conduent"] == ""  # blank
    names = {r["company"] for r in rows()}
    assert {"Newport Harbor Island Resort", "Santander", "Conduent"} <= names
    assert not any(name != name.strip() or name.endswith("*") for name in names)


def test_a_filing_is_the_company_and_the_warn_date() -> None:
    unfi = find("UNFI")
    assert len({store.notice_key(r) for r in unfi}) == 3
    # The same company and date twice is one notice.
    data = workbook(
        {
            "2026": [
                HEADER,
                [dt.datetime(2026, 2, 3), dt.datetime(2026, 2, 4), "Acme", "Warwick", 60],
                [dt.datetime(2026, 2, 3), dt.datetime(2026, 2, 4), "Acme", "Cranston", 5],
            ]
        }
    )
    first, second = ri.parse(data)
    assert store.notice_key(first) == store.notice_key(second)
    assert store.row_key(first) != store.row_key(second)


def test_rhode_island_refuses_what_is_not_the_report(caplog: pytest.LogCaptureFixture) -> None:
    with pytest.raises(ValueError, match="Not a workbook"):
        ri.parse(b"<html><body>Forbidden</body></html>")
    with pytest.raises(ValueError, match="'warn date'"):
        ri.parse(workbook({"2026": [["Date", "Company"], ["1/2/2026", "Acme"]]}))
    extra = workbook({"2026": [[*HEADER, "Contact"], ["1/2/2026", None, "Acme", None, 5]]})
    with caplog.at_level("WARNING", logger="warnbot.sources.ri"):
        [row] = ri.parse(extra)
    assert row["notice_date"] == "2026-01-02" and "contact" in caplog.text


def test_the_workbook_link_is_taken_from_the_page() -> None:
    assert ri.find(PAGE.read_text(encoding="utf-8")) == WORKBOOK
    renamed = '<a href="/sites/g/files/xkgbur571/files/2027-01/WARN_Report.xlsx">Report</a>'
    assert ri.find(renamed) == (
        "https://dlt.ri.gov/sites/g/files/xkgbur571/files/2027-01/WARN_Report.xlsx"
    )
    with pytest.raises(ValueError, match="No link to a workbook"):
        ri.find('<a href="/files/rates.xlsx">Rates</a><a href="/files/warn.pdf">WARN</a>')
    with pytest.raises(ValueError, match="leads off the agency's site"):
        ri.find('<a href="https://example.com/warn.xlsx">WARN Report</a>')


def test_the_page_is_read_and_then_the_workbook_it_links(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = serve(
        monkeypatch,
        [
            httpx.Response(200, content=PAGE.read_bytes()),
            httpx.Response(200, content=FIXTURE.read_bytes()),
        ],
    )
    monkeypatch.setattr(ri, "_since", lambda: dt.date(2025, 1, 1))
    loaded, origin = ri.load()
    assert origin == WORKBOOK
    assert len(loaded) == 12
    assert [(r.method, str(r.url)) for r in asked] == [("GET", ri.PAGE), ("GET", WORKBOOK)]
    assert all(r.headers["User-Agent"] == fetch.USER_AGENT for r in asked)
    assert asked[0].headers["Accept"] == "text/html"
    assert asked[1].headers["Accept"].startswith(ri.XLSX)


def test_a_given_address_is_the_workbook_itself(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = serve(monkeypatch, [httpx.Response(200, content=FIXTURE.read_bytes())])
    _, origin = ri.load("https://dlt.ri.gov/files/warn.xlsx")
    assert [str(r.url) for r in asked] == [origin]


def test_a_refusal_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = serve(monkeypatch, [httpx.Response(403, content=b"")])
    with pytest.raises(httpx.HTTPStatusError):
        ri.load()
    assert len(asked) == 1


@pytest.mark.live
def test_rhode_island_report_loads() -> None:
    loaded, origin = ri.load()
    assert origin.startswith("https://dlt.ri.gov/") and origin.endswith(".xlsx")
    assert loaded
    assert all(r["state"] == "RI" and r["company"] and r["notice_date"] for r in loaded)
    assert min(r["notice_date"] for r in loaded) >= ri._since().isoformat()
