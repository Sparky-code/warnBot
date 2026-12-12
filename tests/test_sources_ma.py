from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

import httpx
import pytest

from warnbot import fetch, store
from warnbot.sources import ma

# The department's page and reports as fetched by warnBot on 2026-12-12: the page cut
# down to its report links, each report to its header and some records, cells as they
# were. The workbooks' author names (file properties) are removed.
FIXTURES = Path(__file__).parent / "fixtures" / "ma"
PAGE = FIXTURES / "warn-page.html"
CURRENT = FIXTURES / "WARN-Report-Week-Ending-12-11-2026.csv"  # fiscal year 2027 so far
FY26 = FIXTURES / "WARN-Report-FY2026.xlsx"
FY25 = FIXTURES / "WARN-Report-FY2025.xlsx"  # has a second, empty sheet

CSV = (
    "https://www.mass.gov/files/csv/2026-12/"
    "WARN%20Report%20for%20the%20Week%20Ending%2012-11-2026.csv"
)
HEADER = "RECEIVED,EMPLOYER,CITY/TOWN,REGION,DATE(S) OF LAYOFFS,# EMPLOYEES IMPACTED\r\n"


def serve(monkeypatch: pytest.MonkeyPatch, answers: list[httpx.Response]) -> list[httpx.Request]:
    asked: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(request)
        return answers[len(asked) - 1]

    real = httpx.Client

    def client(**kwargs: object) -> httpx.Client:
        return real(transport=httpx.MockTransport(handler), **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(httpx, "Client", client)
    monkeypatch.setattr(ma, "DELAY", 0)
    monkeypatch.setattr(ma, "_since", lambda: dt.date(2025, 1, 1))
    return asked


def everything() -> list[dict[str, Any]]:
    return ma.parse(CURRENT.read_bytes(), FY26.read_bytes(), FY25.read_bytes())


def find(rows: list[dict[str, Any]], company: str, date: str) -> dict[str, Any]:
    [row] = [r for r in rows if r["company"].startswith(company) and r["notice_date"] == date]
    return row


def test_massachusetts_records_become_rows() -> None:
    rows, origin = ma.load(None, CURRENT)
    assert origin == str(CURRENT)
    assert len(rows) == 11
    assert rows[0] == {
        "state": "MA",
        "county": "",
        "notice_date": "2026-12-09",  # the day the state received it
        "processed_date": "2026-12-09",
        "effective_date": "2027-02-06",  # "2/6/2027, 3/31/2027, 6/30/2027"
        "company": "Merlin Labs, Inc.",
        "layoff_closure": "",
        "employees": 87,
        "address": "",
        "industry": None,
        "city": "Boston",  # "Boston, MA"
        "region": "Boston",
        "notice_ref": "Merlin Labs, Inc. | 2026-12-09",
    }
    assert set(rows[0]) <= {"state", *store.ROW_FIELDS, *store.EXTRA_FIELDS, *store.OPTIONAL_FIELDS}


def test_the_csv_is_read_as_windows_1252() -> None:
    rows = ma.parse(CURRENT.read_bytes())
    assert rows[-1]["company"] == "Labouré College of Healthcare, Inc."
    assert ma.parse((HEADER + "7/1/2026,Labouré,Milton,Southeast,,5\r\n").encode())[0][
        "company"
    ].endswith("é")


def test_places_are_kept_as_typed_without_the_state() -> None:
    rows = ma.parse(CURRENT.read_bytes())
    statewide = find(rows, "The Catalight", "2026-12-05")
    assert (statewide["city"], statewide["region"]) == (None, "Statewide")
    two = find(rows, "EyePoint", "2026-10-20")  # "Northbridge and Watertown,MA"
    assert (two["city"], two["region"]) == ("Northbridge and Watertown", "Central and Boston")
    assert two["effective_date"] == "2026-12-31"  # "12/31/2026-1/31/2027"


def test_a_workbook_reads_the_same() -> None:
    rows, _ = ma.load(None, FY26)
    assert len(rows) == 16  # 17 records, one without a received date
    cola = find(rows, "The Coca-Cola Company", "2026-06-15")
    assert cola["effective_date"] == "2026-08-15"  # "8/15/26 & 11/30/26"
    assert (cola["city"], cola["employees"]) == ("Northampton", 175)
    corp = find(rows, "S&C Corp", "2025-07-02")
    assert corp["effective_date"] == "2025-06-15"  # a date cell


def test_a_record_without_a_received_date_is_skipped(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level("WARNING", logger="warnbot.sources.ma"):
        rows = ma.parse(FY26.read_bytes())
    assert "without a received date" in caplog.text
    assert not any(r["employees"] == 131 for r in rows)


def test_typed_counts_and_dates() -> None:
    rows = ma.parse(FY25.read_bytes())
    sites = [r for r in rows if r["company"] == "Thermo Fisher Scientific - two (2) locations"]
    assert [(r["city"], r["employees"]) for r in sites] == [
        ("Cambridge", 300),  # "300 (total locations)"
        ("Plainville", None),
    ]
    assert len({r["notice_ref"] for r in sites}) == 1  # two sites, one notice
    assert find(rows, "CVS Health", "2025-02-28")["employees"] == 3  # "3 (residents), 180 (...)"
    assert find(rows, "Immunity Bio", "2025-01-29")["employees"] is None  # "min. 1 - max. 10"
    assert find(rows, "Edaron", "2025-01-14")["effective_date"] is None  # "3/31/12025"
    assert [ma._int(v) for v in (12.0, 12.5, True, "1,250", "about 40", None)] == [
        12,
        None,
        None,
        1250,
        None,
        None,
    ]
    assert ma._date("10/21-2024 - 12/31/2024") == dt.date(2024, 10, 21)
    assert ma._date("Late Sept 2024 - March 2025") is None
    assert ma._date("2/30/2026") is None


def test_an_update_joins_the_notice_it_updates() -> None:
    rows = everything()
    # "*Updated* EMD Serono ..." in the same file as its original.
    update = find(rows, "EMD Serono", "2026-08-12")
    original = find(rows, "EMD Serono", "2026-07-06")
    assert update["company"] == original["company"]
    assert (update["layoff_closure"], original["layoff_closure"]) == ("Updated", "")
    assert update["notice_ref"] == original["notice_ref"] == f"{original['company']} | 2026-07-06"
    # "Brightcove Inc. (Updated)", with "1 additonal" employee.
    brightcove = find(rows, "Brightcove", "2025-05-23")
    assert (brightcove["company"], brightcove["employees"]) == ("Brightcove Inc.", 1)
    assert brightcove["notice_ref"] == "Brightcove Inc. | 2025-03-10"


def test_an_update_is_followed_back_through_earlier_updates_and_reports() -> None:
    rows = everything()
    # Community Healthlink: the original in the FY26 workbook, five updates after it,
    # three of them in the CSV under another spelling of the towns.
    chain = [r for r in rows if r["company"].startswith("Community Healthlink")]
    assert len(chain) == 6
    assert {r["notice_ref"] for r in chain} == {"Community Healthlink, Inc. (aka CHL) | 2026-05-01"}
    # "*Updated* Revvity" in the CSV, "Revvity, Inc." in the workbook.
    assert find(rows, "Revvity", "2026-09-25")["notice_ref"] == "Revvity, Inc. | 2025-10-08"


def test_an_update_stays_with_its_own_town() -> None:
    rows = everything()
    refs = {
        (r["city"], r["notice_date"]): r["notice_ref"] for r in rows if "Revvity" in r["company"]
    }
    assert (
        refs["Boston", "2026-03-24"] == refs["Boston", "2025-10-03"] == "Revvity, Inc. | 2025-09-10"
    )
    assert refs["Lawrence", "2025-12-01"] == "Revvity, Inc. | 2025-10-08"
    # Replimune: Woburn's update arrived the day Framingham's own notice did.
    assert find(rows, "Replimune", "2026-04-13")["notice_ref"] == "Replimune, Inc. | 2026-04-13"
    woburn, framingham = (
        next(r for r in rows if r["company"] == "Replimune, Inc." and r["city"] == city)
        for city in ("Woburn", "Framingham")
    )
    updated = [r for r in rows if r["company"] == "Replimune, Inc." and r["layoff_closure"]]
    assert [r["notice_ref"] for r in updated] == ["Replimune, Inc. | 2026-04-13"]
    assert framingham["notice_ref"] == "Replimune, Inc. | 2026-04-17"
    assert woburn["city"] == "Woburn"


def test_an_update_with_no_original_in_reach_is_its_own_notice() -> None:
    def report(*lines: str) -> bytes:
        return (HEADER + "".join(f"{line}\r\n" for line in lines)).encode()

    rows = ma.parse(
        report(
            '8/1/2026,*Updated* Acme Inc.,"Lynn, MA",Northeast,10/1/2026,40',
            '7/2/2025,*Updated* Acme Inc.,"Lynn, MA",Northeast,9/1/2025,30',
            '6/30/2025,Acme Inc.,"Lynn, MA",Northeast,9/1/2025,25',
            '3/1/2026,*Updated* Bolt LLC,"Salem, MA",Northeast,5/1/2026,10',
        )
    )
    # An update of 2026 looks back to 1 July 2025: it finds the earlier update, not the
    # original of 30 June 2025 that the earlier update itself goes back to.
    assert [r["notice_ref"] for r in rows] == [
        "Acme Inc. | 2025-07-02",
        "Acme Inc. | 2025-06-30",
        "Acme Inc. | 2025-06-30",
        "Bolt LLC | 2026-03-01",
    ]
    assert rows[3]["layoff_closure"] == "Updated"


def test_rows_before_the_window_are_left_out_but_still_found_by_updates() -> None:
    files = (CURRENT.read_bytes(), FY26.read_bytes(), FY25.read_bytes())
    assert min(r["notice_date"] for r in ma.parse(*files)) == "2024-07-02"
    rows = ma.parse(*files, since=dt.date(2025, 3, 1))
    assert min(r["notice_date"] for r in rows) == "2025-03-10"
    # Kovalus's original (25 February 2025) is outside the window; its update keeps the reference.
    kovalus = find(rows, "Kovalus", "2025-08-08")
    assert kovalus["notice_ref"] == "Kovalus Separation Solutions, LLC | 2025-02-25"


def test_the_page_gives_the_csv_and_the_fiscal_years_in_reach() -> None:
    page = PAGE.read_text(encoding="utf-8")
    fy26 = "https://www.mass.gov/doc/fy26-warn-report-0/download"
    fy25 = "https://www.mass.gov/doc/fy25-warn-report/download"
    assert ma.links(page, 2025) == [CSV, fy26, fy25]
    assert ma.links(page, 2026) == [CSV, fy26]
    assert ma.links(page, 2027) == [CSV]
    with pytest.raises(ValueError, match="No WARN report CSV"):
        ma.links("<html><body><p>Moved.</p></body></html>", 2025)


def test_a_run_reads_the_page_the_csv_and_two_workbooks(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = serve(
        monkeypatch,
        [
            httpx.Response(200, content=PAGE.read_bytes()),
            httpx.Response(200, content=CURRENT.read_bytes()),
            httpx.Response(200, content=FY26.read_bytes()),
            httpx.Response(200, content=FY25.read_bytes()),
        ],
    )
    rows, origin = ma.load()
    assert origin == ma.PAGE
    assert [str(request.url) for request in asked] == [
        ma.PAGE,
        CSV,
        "https://www.mass.gov/doc/fy26-warn-report-0/download",
        "https://www.mass.gov/doc/fy25-warn-report/download",
    ]
    assert all(request.headers["User-Agent"] == fetch.USER_AGENT for request in asked)
    assert len(rows) == 41  # 11 + 16 + the 14 of the FY25 workbook received in 2025
    assert min(r["notice_date"] for r in rows) == "2025-01-14"
    assert len({r["notice_ref"] for r in rows}) == 24


def test_a_redirect_is_not_followed(monkeypatch: pytest.MonkeyPatch) -> None:
    moved = httpx.Response(301, headers={"Location": "https://www.mass.gov/files/documents/x.xlsx"})
    asked = serve(
        monkeypatch,
        [
            httpx.Response(200, content=PAGE.read_bytes()),
            httpx.Response(200, content=CURRENT.read_bytes()),
            moved,
        ],
    )
    with pytest.raises(httpx.HTTPStatusError):
        ma.load()
    assert len(asked) == 3


def test_a_given_address_is_read_as_one_report(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = serve(monkeypatch, [httpx.Response(200, content=FY26.read_bytes())])
    rows, origin = ma.load("https://www.mass.gov/doc/fy26-warn-report-0/download")
    assert origin == str(asked[0].url) == "https://www.mass.gov/doc/fy26-warn-report-0/download"
    assert len(asked) == 1 and len(rows) == 16


def test_a_file_that_is_not_a_report_is_refused() -> None:
    with pytest.raises(ValueError, match="No WARN report"):
        ma.parse(b"<html><body>Access denied</body></html>")
    with pytest.raises(ValueError, match="lacks column"):
        ma.parse(b"RECEIVED,COMPANY\r\n7/1/2026,Acme\r\n")


@pytest.mark.live
def test_live_massachusetts_reports_answer() -> None:
    rows, origin = ma.load()
    assert origin == ma.PAGE
    assert len(rows) > 50
    assert all(row["state"] == "MA" and row["company"] and row["notice_date"] for row in rows)
