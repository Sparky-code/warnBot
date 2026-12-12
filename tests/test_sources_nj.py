from __future__ import annotations

import datetime as dt
import io
from pathlib import Path
from typing import Any

import httpx
import pytest
from openpyxl import Workbook

from warnbot import fetch, store
from warnbot.sources import nj

# Rows cut from the department's workbook as read on 2026-12-11, cells as they were:
# seven of its sheets, each with its header and a few rows (no contact details in the file).
FIXTURE = Path(__file__).parent / "fixtures" / "nj" / "WARN_Notice_Archive.xlsx"

HEADER = ["Company", "City", "Month Posted", "Effective Date", "Workforce Affected"]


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


def rows() -> list[dict[str, Any]]:
    return nj.load(None, FIXTURE)[0]


def find(company: str, month: str) -> list[dict[str, Any]]:
    return [r for r in rows() if r["company"] == company and r["notice_date"].startswith(month)]


def test_new_jersey_rows_become_rows() -> None:
    loaded, origin = nj.load(None, FIXTURE)
    assert origin == str(FIXTURE)
    assert len(loaded) == 31
    assert loaded[0] == {
        "state": "NJ",
        "county": "",
        "notice_date": "2026-01-01",  # the month it was posted in; no day is published
        "processed_date": None,
        "effective_date": "2026-04-12",
        "company": "The Fresh Market",
        "layoff_closure": "",
        "employees": 55,
        "address": "",
        "industry": None,
        "city": "Montvale",
        "region": None,
        "date_precision": "month",
        "notice_ref": "The Fresh Market | 2026-01",
    }
    assert set(loaded[0]) == {
        "state",
        *store.ROW_FIELDS,
        *store.EXTRA_FIELDS,
        *store.OPTIONAL_FIELDS,
    }


def test_every_sheet_is_read_under_its_own_year() -> None:
    assert sorted({r["notice_date"][:4] for r in rows()}) == [
        "2007",
        "2009",
        "2020",
        "2023",
        "2024",
        "2025",
        "2026",
    ]
    assert all(r["notice_date"].endswith("-01") and r["date_precision"] == "month" for r in rows())


def test_the_first_date_of_a_typed_effective_date_is_kept() -> None:
    [lifetime] = find("Lifetime Brands", "2026-01")
    assert lifetime["effective_date"] == "2026-04-10"  # "4/10/26 - 11/26/26"
    [prudential] = find("Prudential Financial Inc.", "2024-11")
    assert prudential["effective_date"] == "2024-12-27"  # "12/27/24 - 4/17/2025"
    [johnson] = find("JOHNSON CONTROLS", "2007-01")  # cells end in a no-break space
    assert (johnson["city"], johnson["effective_date"], johnson["employees"]) == (
        "NEW BRUNSWICK",
        "2007-03-04",
        102,
    )


def test_an_effective_date_far_from_its_year_is_left_out() -> None:
    [home] = find("burlington woods nursing home", "2020-09")  # the cell says 3030-08-23
    assert home["effective_date"] is None
    assert nj._date("7/723 - 8/2023", 2023) is None
    assert nj._date("1/10/24/, 2/13/24", 2024) == "2024-01-10"
    assert nj._date(dt.datetime(2027, 3, 8), 2026) == "2027-03-08"
    assert nj._date(None, 2026) is None


def test_the_number_affected_is_read_from_text_too() -> None:
    [amazon] = find("Amazon", "2026-01")
    assert amazon["employees"] == 871  # "240 (Passaic), 417 (Bergen), 141 (Monmouth), ..."
    assert amazon["city"] == "Passaic, Bergen, Monmouth, Hudson, Statewide"
    [cornell] = find("CORNELL HALL NURSING HOME - ST BARNABAS", "2009-10")
    assert cornell["employees"] == 200  # "*200"
    [metal] = find("METAL TEXTILES CORPORATION", "2009-05")
    assert metal["employees"] is None  # "TBA"
    assert [nj._int(v) for v in ("-", "\xa0\xa0", "1,250", "about 40", 12.0, True)] == [
        None,
        None,
        1250,
        None,
        12,
        None,
    ]


def test_footnotes_and_continuation_lines_are_not_rows() -> None:
    companies = [r["company"] for r in rows()]
    assert not any(c.startswith("* Most employees") for c in companies)
    assert "E*TRADE FINANCIAL" in companies  # an asterisk in a name is kept
    assert len(find("Siemens Healthcare Diagnostics Inc.", "2024-09")) == 1


def test_a_row_without_its_month_takes_the_month_around_it() -> None:
    [squibb] = find("Bristol Myers Squibb", "2024")  # its month cell holds ","
    assert squibb["notice_date"] == "2024-11-01"
    assert squibb["effective_date"] == "2025-02-13"


def test_a_stray_month_is_skipped_when_its_neighbours_disagree(
    caplog: pytest.LogCaptureFixture,
) -> None:
    data = workbook(
        {
            "2026 WARN Notices": [
                HEADER,
                ["Acme", "Newark", "May", dt.datetime(2026, 7, 1), 60],
                ["Bolt", "Camden", "?", dt.datetime(2026, 7, 2), 61],
                ["Crate", "Trenton", "June", dt.datetime(2026, 8, 1), 62],
            ]
        }
    )
    with caplog.at_level("WARNING", logger="warnbot.sources.nj"):
        loaded = nj.parse(data)
    assert [r["company"] for r in loaded] == ["Acme", "Crate"]
    assert "Bolt" in caplog.text


def test_rows_copied_from_the_next_year_are_skipped() -> None:
    # The 2023 and 2024 sheets end with rows of the following year's sheet.
    assert [r["notice_date"] for r in find("ACME Markets Inc.", "20")] == ["2024-01-01"]
    assert [r["notice_date"] for r in find("Bristol Myers Squibb (BMS)", "20")] == [
        "2025-02-01"
    ] * 2
    # This copy's effective date differs from the 2025 sheet's row; it is still a copy.
    [geodis] = find("GEODIS Logistics", "20")
    assert (geodis["notice_date"], geodis["effective_date"]) == ("2025-03-01", "2025-07-31")
    assert find("Walmart", "2024") == find("Walmart", "2024-11")


def test_a_late_row_that_is_not_a_copy_is_kept() -> None:
    data = workbook(
        {
            "2026 WARN Notices": [HEADER, ["Acme", "Newark", "January", None, 60]],
            "2025 WARN Notices": [
                HEADER,
                ["Bolt", "Camden", "December", None, 61],
                ["Crate", "Trenton", "March", None, 62],  # added out of order
                ["Acme", "Newark", "January", None, 60],  # 2026's row
            ],
        }
    )
    assert [(r["company"], r["notice_date"]) for r in nj.parse(data)] == [
        ("Acme", "2026-01-01"),
        ("Bolt", "2025-12-01"),
        ("Crate", "2025-03-01"),
    ]


def test_a_filing_is_the_company_and_the_month() -> None:
    squibb = find("Bristol Myers Squibb (BMS)", "2025-02")
    assert [r["employees"] for r in squibb] == [67, 223]
    assert len({store.notice_key(r) for r in squibb}) == 1
    assert len({store.row_key(r) for r in squibb}) == 2
    walmart = find("Walmart", "2025")  # February and May
    assert len({store.notice_key(r) for r in walmart}) == 2
    # A row corrected in place stays with its notice.
    corrected = {**squibb[0], "employees": 70, "effective_date": "2025-05-01"}
    assert store.notice_key(corrected) == store.notice_key(squibb[0])
    assert store.row_key(corrected) != store.row_key(squibb[0])


def test_a_row_listed_twice_is_one_row_in_the_store() -> None:
    wyndham = find("Club Wyndham Atlantic City Skyline", "2025-10")
    assert len(wyndham) == 2
    assert len({store.row_key(r) for r in wyndham}) == 1


def test_new_jersey_refuses_what_is_not_the_archive(caplog: pytest.LogCaptureFixture) -> None:
    with pytest.raises(ValueError, match="Not a workbook"):
        nj.parse(b"<html><head><script src='/_Incapsula_Resource'></script></head></html>")
    with pytest.raises(ValueError, match="No sheet of notices"):
        nj.parse(workbook({"Sheet1": [["Hello"]]}))
    with pytest.raises(ValueError, match="month posted"):
        nj.parse(workbook({"2026 WARN Notices": [["Company", "City"], ["Acme", "Newark"]]}))
    extra = workbook(
        {"2026 WARN Notices": [[*HEADER, "County"], ["Acme", "Newark", "May", None, 5, "Essex"]]}
    )
    with caplog.at_level("WARNING", logger="warnbot.sources.nj"):
        [row] = nj.parse(extra)
    assert row["company"] == "Acme" and "county" in caplog.text


def test_the_archive_is_asked_for_once_as_warnbot(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[httpx.Request] = []

    def get(url: str, **kwargs: Any) -> httpx.Response:
        request = httpx.Request("GET", url, headers=kwargs["headers"])
        asked.append(request)
        return httpx.Response(200, content=FIXTURE.read_bytes(), request=request)

    monkeypatch.setattr(httpx, "get", get)
    loaded, origin = nj.load()
    assert len(loaded) == 31 and origin == nj.FILE
    assert [str(r.url) for r in asked] == [nj.FILE]
    assert asked[0].headers["User-Agent"] == fetch.USER_AGENT


def test_a_refusal_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def get(url: str, **kwargs: Any) -> httpx.Response:
        return httpx.Response(403, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", get)
    with pytest.raises(httpx.HTTPStatusError):
        nj.load()


@pytest.mark.live
def test_new_jersey_archive_loads() -> None:
    loaded, origin = nj.load()
    assert origin == nj.FILE
    assert len(loaded) > 2000
    assert all(r["state"] == "NJ" and r["company"] and r["notice_date"] for r in loaded)
    assert min(r["notice_date"] for r in loaded) == "2004-01-01"
