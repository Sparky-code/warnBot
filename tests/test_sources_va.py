from __future__ import annotations

from pathlib import Path

import pytest

from tests.web import serve
from warnbot import fetch, store
from warnbot.sources import va

# Nine real records from virginiaworks.gov's table, with the page's own markup;
# the contact person and the union officers are replaced.
FIXTURE = Path(__file__).parent / "fixtures" / "va" / "warn-notices.html"
PAGE = FIXTURE.read_text(encoding="utf-8")


def test_virginia_records_become_rows() -> None:
    rows, origin = va.load(None, FIXTURE)
    assert origin == str(FIXTURE)
    assert len(rows) == 9
    assert rows[0] == {
        "state": "VA",
        "county": "",
        "notice_date": "2026-11-13",
        "processed_date": None,
        "effective_date": "2027-01-05",
        "company": "Huntington Ingalls Mission Technologies",  # trailing space in the page
        "layoff_closure": "Layoff",
        "employees": 58,
        "address": "1887 Viking Avenue, Virginia Beach, VA 23452",
        "industry": None,
        "city": "Virginia Beach",
        "region": None,
        "notice_ref": "Huntington Ingalls Mission Technologies | 2026-11-13",
    }


def test_the_location_is_the_city_and_the_address_is_the_employers() -> None:
    rows = va.parse(PAGE)
    endeavors, sandston = rows[1], rows[6]
    assert endeavors["address"] == "6363 De Zavala Road, San Antonio, TX 78249"
    assert endeavors["city"] == "Statewide"  # kept as typed, less the state
    assert sandston["city"] == "Sandston"  # "Sandston, VA, VA"
    assert va._city("Fairfax, Alexandria & Reston, VA") == "Fairfax, Alexandria & Reston"
    assert va._city("Washington, DC, DC") == "Washington, DC"
    assert va._city(", VA") is None


def test_a_filing_with_several_worksites_is_one_notice() -> None:
    rows = va.parse(PAGE)
    arlington, falls_church = rows[3], rows[4]
    assert arlington["city"] != falls_church["city"]
    assert arlington["notice_ref"] == falls_church["notice_ref"]
    assert store.notice_key(arlington) == store.notice_key(falls_church)
    assert store.row_key(arlington) != store.row_key(falls_church)
    assert len({store.notice_key(row) for row in rows}) == 7


def test_a_rescinded_notice_keeps_the_reference_of_the_notice_it_withdraws() -> None:
    aerofarms = va.parse(PAGE)[5]
    assert aerofarms["company"] == "AeroFarms, Inc. - Rescinded"
    assert aerofarms["notice_ref"] == "AeroFarms, Inc. | 2026-04-29"
    assert va._RESCINDED.sub("", "JELD-WEN-rescinded") == "JELD-WEN"
    assert va._RESCINDED.sub("", "Grucci, Inc. *notice rescinded") == "Grucci, Inc."


def test_several_notice_types_are_joined_and_no_number_is_none() -> None:
    rows = va.parse(PAGE)
    assert rows[7]["layoff_closure"] == "Closure, Layoff"
    assert rows[8]["layoff_closure"] == "Realignment"
    assert rows[8]["employees"] is None  # "0" in the page


def test_contacts_and_union_officers_are_never_kept() -> None:
    assert "Pat Example" in PAGE and "P.O. Box 555" in PAGE
    rows = va.parse(PAGE)
    assert not any("Example" in str(v) or "555" in str(v) for row in rows for v in row.values())


def test_virginia_reports_an_unrecognised_column(caplog: pytest.LogCaptureFixture) -> None:
    page = PAGE.replace("<th>Location</th>", "<th>Location</th><th>NAICS</th>")
    with caplog.at_level("WARNING", logger="warnbot.sources.va"):
        rows = va.parse(page)
    assert "NAICS" in caplog.text
    assert rows[0]["company"] == "Huntington Ingalls Mission Technologies"


def test_virginia_refuses_a_page_without_its_table() -> None:
    with pytest.raises(ValueError, match="No notice table"):
        va.parse("<html><body>Access denied</body></html>")
    with pytest.raises(ValueError, match="Notice Date"):
        va.parse(PAGE.replace("<th>Notice Date</th>", "<th>Date</th>"))


def test_records_without_a_company_or_a_date_are_skipped() -> None:
    assert len(va.parse(PAGE.replace("<td>11/13/2026</td>", "<td></td>"))) == 8
    assert len(va.parse(PAGE.replace("<b>SONOCO</b>", "<b></b>"))) == 8


def test_the_page_is_asked_for_once_as_warnbot(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = serve(monkeypatch, FIXTURE)
    rows, origin = va.load()
    assert len(rows) == 9 and origin == va.PAGE
    assert [str(r.url) for r in asked] == [va.PAGE]
    assert asked[0].headers["User-Agent"] == fetch.USER_AGENT


def test_an_impact_date_printed_as_the_day_of_reading_is_none() -> None:
    import datetime as dt
    import re

    # Where a notice has no impact date, the page prints the day it is read.
    first = re.search(r"<tbody>\s*<tr><td>.*?</td><td>[^<]*</td><td>([^<]*)</td>", PAGE, re.S)
    assert first is not None
    printed = first.group(1).strip()
    month, day, year = (int(p) for p in printed.split("/"))
    shown = dt.date(year, month, day)
    assert va.parse(PAGE)[0]["effective_date"] == shown.isoformat()  # a saved page: as printed
    assert va.parse(PAGE, read_on=shown)[0]["effective_date"] is None
    next_day = shown + dt.timedelta(days=1)
    assert va.parse(PAGE, read_on=next_day)[0]["effective_date"] == shown.isoformat()
    far = shown - dt.timedelta(days=30)
    assert va.parse(PAGE, read_on=far)[0]["effective_date"] == shown.isoformat()
