from __future__ import annotations

from pathlib import Path

import pytest

from warnbot import store
from warnbot.sources import ny

# Records as the dashboard's "WARN List" view exported them on 2026-12-11.
FIXTURE = Path(__file__).parent / "fixtures" / "ny" / "warn_list.csv"
HEADER = FIXTURE.read_text(encoding="utf-8").splitlines()[0]


def test_new_york_records_become_rows() -> None:
    rows, origin = ny.load(None, FIXTURE)
    assert origin == str(FIXTURE)
    assert len(rows) == 10
    assert rows[0] == {
        "state": "NY",
        "county": "Schenectady County",
        "notice_date": "2026-01-12",
        "processed_date": "2026-02-13",
        "effective_date": "2026-04-12",
        "company": "TL Cannon Management Corp. - Applebee's (Capital)",
        "layoff_closure": "Closure Permanent",
        "employees": 15,
        "address": "268 Saratoga Road Glenville, NY, 12302",
        "industry": "Accommodation and Food Services",
        "city": None,
        "region": "Albany-Rensselaer-Schenectady",
        "notice_ref": "TL Cannon Management Corp. - Applebee's (Capital) | 2026-01-12",
    }
    assert set(rows[0]) == {"state", *store.ROW_FIELDS, *store.EXTRA_FIELDS, "notice_ref"}


def test_new_york_placeholders_are_left_blank() -> None:
    rows, _ = ny.load(None, FIXTURE)
    by_company = {r["company"]: r for r in rows}
    assert by_company["Peraton Inc."]["county"] == ""  # "n/a" in the export
    assert by_company["NY HEAT, LLC. (The Lambs Club)"]["layoff_closure"] == "Layoff"  # "N/A"
    assert by_company["East 54 Hotel Management, LLC."]["layoff_closure"] == "Closure Temporary"
    assert by_company["Morgan Stanley"]["county"] == "New York County"


def test_new_york_amendments_and_rescissions_stay_separate_rows() -> None:
    rows, _ = ny.load(None, FIXTURE)
    amended = [r for r in rows if r["company"] == "Klēn Space, Inc."]
    # One site, one notice date, posted three times: the same notice, three rows.
    assert [r["processed_date"] for r in amended] == ["2025-10-31", "2025-10-11", "2025-10-07"]
    assert len({store.notice_key(r) for r in amended}) == 1
    assert len({store.row_key(r) for r in amended}) == 3
    rescinded = [r for r in rows if "(Rescission)" in r["company"]]
    assert [r["employees"] for r in rescinded] == [0]


def test_new_york_skips_records_without_a_business_or_notice_date() -> None:
    blank = ",2026-04-12,1/12/2026,2026-02-13,1 Main St,Kings,Retail Trade,Closure,Permanent,,,1,5"
    undated = (
        "No Date Inc,2026-04-12,,2026-02-13,1 Main St,Kings,Retail Trade,Closure,Permanent,,,1,5"
    )
    kept = "Kept Inc,2026-04-12,1/12/2026,,1 Main St,Kings,Retail Trade,Closure,Permanent,,,1,"
    rows = ny.parse("\n".join([HEADER, blank, undated, kept]))
    assert [(r["company"], r["county"], r["employees"]) for r in rows] == [
        ("Kept Inc", "Kings County", None)
    ]
    assert rows[0]["processed_date"] is None


def test_new_york_reads_the_county_view_columns_too() -> None:
    # The dashboard's first view names the columns slightly differently and repeats the count.
    header = (
        "Business Legal Name,Date Layoff/Closure Starts,Date of WARN Notice ,Date Posted  ,"
        "Impacted Site Address,Impacted Site County,Layoff or Closure?,"
        "Permanent or Temporary Layoff?,Reason for Layoff/Closure   ,Index,"
        "Number of Affected Workers ,Number of Affected Workers "
    )
    record = (
        '420 Park FB LLC,2026-07-06,2026-04-06,2026-05-26,"420 Park Ave S  New York, NY, 10016",'
        "New York,Closure,Permanent,Building Renovations Contract Loss,1,42,42"
    )
    (row,) = ny.parse(f"{header}\n{record}\n")
    assert (row["notice_date"], row["employees"], row["county"]) == (
        "2026-04-06",
        42,
        "New York County",
    )
    assert (row["industry"], row["region"]) == (None, None)


def test_new_york_reports_an_unrecognised_column(caplog: pytest.LogCaptureFixture) -> None:
    lines = FIXTURE.read_text(encoding="utf-8").splitlines()
    text = "\n".join([lines[0] + ",Union Representation", lines[1] + ",Yes"])
    with caplog.at_level("WARNING", logger="warnbot.sources.ny"):
        rows = ny.parse(text)
    assert len(rows) == 1
    assert "union representation" in caplog.text
    assert "index" not in caplog.text  # known and deliberately not stored


def test_new_york_refuses_something_that_is_not_the_export(tmp_path: Path) -> None:
    path = tmp_path / "page.csv"
    path.write_text("<!DOCTYPE html><html lang=en><head></head></html>", encoding="utf-8")
    with pytest.raises(ValueError, match="Not the New York WARN export"):
        ny.load(None, path)
    with pytest.raises(ValueError, match="Not the New York WARN export"):
        ny.parse("")


def test_a_region_holding_contact_details_is_dropped() -> None:
    assert ny._region("Hempstead/Long Beach") == "Hempstead/Long Beach"
    assert ny._region("Office of Someone, 100 Example St; someone@example.gov") is None
    assert ny._region("Suite 1200, 10007") is None
    assert ny._region("Not Found") is None


def test_a_rescission_stays_with_the_notice_it_rescinds() -> None:
    header = "Business Legal Name,Date of WARN Notice,Impacted Site Address\n"
    rows = ny.parse(
        header + "Acme Corp,1/12/2026,1 Main St\n" + "Acme Corp (Rescission),1/12/2026,1 Main St\n"
    )
    assert [r["company"] for r in rows] == ["Acme Corp", "Acme Corp (Rescission)"]
    assert rows[0]["notice_ref"] == rows[1]["notice_ref"] == "Acme Corp | 2026-01-12"
