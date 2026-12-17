from __future__ import annotations

from pathlib import Path

import pytest

from tests.web import serve
from warnbot import fetch
from warnbot.sources import ut

# The page as a GitHub runner fetched it on 2026-12-13, cut to the 2026, 2025
# and 2024 tables with six, seven and two of their records, without the
# department's contact under them.
FIXTURE = Path(__file__).parent / "fixtures" / "ut" / "warn-notices.html"


@pytest.fixture(autouse=True)
def in_2026(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ut, "_years", lambda: [2026, 2025])


def by_company(rows: list[dict[str, object]]) -> dict[object, dict[str, object]]:
    return {row["company"]: row for row in rows}


def test_utah_records_become_rows() -> None:
    rows, origin = ut.load(None, FIXTURE)
    assert origin == str(FIXTURE)
    assert len(rows) == 6 + 7
    assert rows[1] == {
        "state": "UT",
        "county": "",
        "notice_date": "2026-09-23",
        "processed_date": None,
        "effective_date": None,
        "company": "Domo Inc.",
        "layoff_closure": "",
        "employees": 175,
        "address": "",
        "industry": None,
        "city": "American Fork",
        "region": None,
        "notice_ref": "Domo Inc. | 2026-09-23",
    }


def test_this_year_and_last_are_read_by_their_headings() -> None:
    rows, _ = ut.load(None, FIXTURE)
    assert {row["notice_date"][:4] for row in rows} == {"2026", "2025"}
    assert rows[0]["company"] == "Point Designs" and rows[-1]["company"] == "Straight Smile"
    # The tables are found by the year above them, not by their place on the page.
    page = FIXTURE.read_text(encoding="utf-8")
    first, rest = page.split('<h2 align="left">2025</h2>', 1)
    middle, last = rest.split('<h2 align="left">2024</h2>', 1)
    moved = (
        first
        + '<h2 align="left">2024</h2>'
        + last.replace("</div>", '<h2 align="left">2025</h2>' + middle + "</div>", 1)
    )
    assert ut.parse(moved) == rows


def test_a_year_heading_without_a_table_is_passed_over() -> None:
    page = FIXTURE.read_text(encoding="utf-8").replace(
        "<h2>WARN Notices</h2>", '<h2>WARN Notices</h2>\n<h2 align="left">2027</h2>'
    )
    assert ut.parse(page, [2027, 2026]) == ut.parse(page, [2026])


def test_a_new_year_without_its_table_reads_last_year() -> None:
    rows = ut.parse(FIXTURE.read_text(encoding="utf-8"), [2027, 2026])
    assert len(rows) == 6 and {row["notice_date"][:4] for row in rows} == {"2026"}


def test_dates_typed_loosely() -> None:
    rows = by_company(ut.load(None, FIXTURE)[0])
    assert rows["Point Designs"]["notice_date"] == "2026-10-30"  # "10/30/26"
    assert rows["Clearfield Job Corps"]["notice_date"] == "2025-06-02"  # "06/2/25"


@pytest.mark.parametrize(
    ("text", "date"),
    [
        ("10/30/26", "2026-10-30"),
        ("06/2/25", "2025-06-02"),
        ("08/31//2022", "2022-08-31"),
        ("03/09/2020&", "2020-03-09"),
        ("03/05/14 Updated", "2014-03-05"),
        ("05/2009", None),
        ("02/30/26", None),
        ("", None),
    ],
)
def test_dates(text: str, date: str | None) -> None:
    assert ut._date(text) == date


def test_one_town_is_the_city_and_anything_else_the_address() -> None:
    rows = by_company(ut.load(None, FIXTURE)[0])
    places = {
        "Provo Canyon School": (None, "Provo and Springville"),
        "Crimson Heights": (None, "St. George, Cedar City, Spanish Fork"),
        "Nordstrom Card Services": (None, "State of Utah"),
        "De La Rue Authentication Solutions inc.": (None, "Utah"),
        "Athena Services International": (None, "Statewide"),
        "Vimo, Inc": (None, "Logan (nationwide)"),
        "Straight Smile": ("Lehi", ""),
    }
    for company, place in places.items():
        assert (rows[company]["city"], rows[company]["address"]) == place, company


def test_numbers_with_words_after_them() -> None:
    assert ut._int("645 Revised") == 645
    assert ut._int("1,270") == 1270
    assert ut._int("") is None


def test_a_run_reads_the_page_once(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = serve(monkeypatch, FIXTURE)
    rows, origin = ut.load()
    assert [str(r.url) for r in asked] == [ut.PAGE] == [origin]
    assert asked[0].headers["User-Agent"] == fetch.USER_AGENT
    assert len(rows) == 13 and min(row["notice_date"] for row in rows) >= "2025-01-01"
