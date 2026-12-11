from __future__ import annotations

from pathlib import Path

import pytest

from warnbot.sources import pa

# Real panels cut from the L&I page as read on 2026-12-11 (see the comment in the file).
FIXTURE = Path(__file__).parent / "fixtures" / "pa" / "warn-notices.html"


def page() -> str:
    return FIXTURE.read_text(encoding="utf-8")


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "pa.html"
    path.write_text(text, encoding="utf-8")
    return path


def test_pennsylvania_panels_become_rows() -> None:
    rows, origin = pa.load(None, FIXTURE)
    assert origin == str(FIXTURE)
    assert len(rows) == 8
    assert rows[0] == {
        "state": "PA",
        "county": "Tioga County",
        "notice_date": "2026-12-01",  # the month it is listed under; no day is published
        "processed_date": None,
        "effective_date": "2026-12-31",  # "beginning 12/31/2026; ending 2/6/2027"
        "company": "Mountain Laurel Recovery Center",
        "layoff_closure": "Closure",
        "employees": 98,
        "address": "355 Church Street, Westfield, PA 16950",
        "industry": None,
        "city": "Westfield",
        "region": None,
        "date_precision": "month",
        "notice_ref": "Mountain Laurel Recovery Center | 2026-12",
    }
    assert (rows[1]["company"], rows[1]["effective_date"]) == ("Almo Corporation", "2027-02-05")


def test_every_year_is_read_whatever_its_heading_looks_like() -> None:
    rows = pa.parse(page())
    assert sorted({r["notice_date"] for r in rows}) == [
        "2023-04-01",
        "2024-11-01",
        "2026-01-01",
        "2026-12-01",
    ]


def test_a_panel_listing_several_sites_gives_a_row_per_site() -> None:
    giant = [r for r in pa.parse(page()) if r["company"] == "The GIANT Company, LLC."]
    assert [(r["address"], r["county"], r["employees"], r["effective_date"]) for r in giant] == [
        ("216 East Fairmont Street, Coopersburg, PA 18036", "Lehigh County", 104, "2026-03-13"),
        ("86 Glocker Way, Pottstown, PA 19465", "Montgomery County", 84, "2026-03-20"),
        ("315 York Road, Willow Grove, PA 19090", "Montgomery County", 105, "2026-04-03"),
    ]


def test_free_text_values_are_read_cautiously() -> None:
    rows = {r["company"]: r for r in pa.parse(page())}
    bank = rows["Citizens Bank"]
    # "# AFFECTED: TBD", and the dates on their own lines under "EFFECTIVE DATES:".
    assert (bank["employees"], bank["effective_date"]) == (None, "2025-01-15")
    assert bank["address"].startswith(
        "1. 2497 Aramingo Avenue, Suite 2, Philadelphia, PA 19125, 2."
    )
    bridal = rows["David’s Bridal, LLC"]
    # A nationwide count is not Pennsylvania's; a list of counties is left as typed.
    assert (bridal["employees"], bridal["city"]) == (None, None)
    assert bridal["county"].startswith("Allegheny (4 locations) Blair")
    # No "EFFECTIVE DATE" line at all.
    assert rows["Santander Bank, N.A."]["effective_date"] is None


def test_panels_without_an_employer_or_a_month_are_skipped(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    text = page()
    assert text.count(">Almo Corporation<") == 1
    text = text.replace(">Almo Corporation<", "> <")
    assert text.count(">November<") == 1
    text = text.replace(">November<", ">Archive<")
    with caplog.at_level("WARNING", logger="warnbot.sources.pa"):
        rows, _ = pa.load(None, write(tmp_path, text))
    assert len(rows) == 6
    assert {"Almo Corporation", "Citizens Bank"}.isdisjoint(r["company"] for r in rows)
    assert "not a month, skipped: Archive" in caplog.text


def test_pennsylvania_reports_an_unrecognised_label(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    assert "<p>COUNTY:" in page()
    text = page().replace("<p>COUNTY:", "<p>NAICS CODE: 62<br />\nCOUNTY:", 1)
    with caplog.at_level("WARNING", logger="warnbot.sources.pa"):
        rows, _ = pa.load(None, write(tmp_path, text))
    assert "NAICS CODE" in caplog.text
    assert (rows[0]["county"], rows[0]["employees"]) == ("Tioga County", 98)


def test_pennsylvania_refuses_a_page_without_notices(tmp_path: Path) -> None:
    denied = "<html><body><h1>Access Denied</h1></body></html>"
    with pytest.raises(ValueError, match="No notice accordions"):
        pa.load(None, write(tmp_path, denied))


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("12/1/2026", "2026-12-01"),
        ("4/28/26", "2026-04-28"),
        ("5/1​/2026", "2026-05-01"),
        ("Beginning: 12/31/2025; Ending: 6/30/2026", "2025-12-31"),
        ("Beginning February/March 2024; Ending July 1, 2024", "2024-07-01"),
        ("13/45/2026", None),
        ("May 19, 23, 30", None),
        ("", None),
    ],
)
def test_effective_dates(text: str, expected: str | None) -> None:
    assert pa._date(pa._text(text)) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("98", 98),
        ("1,250", 1250),
        ("253 (173 @ Allentown and 80 @ Greensburg)", 253),
        ("9,236 Nationwide; PA total pending verification", None),
        ("Unknown", None),
        ("", None),
    ],
)
def test_numbers_affected(text: str, expected: int | None) -> None:
    assert pa._int(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Tioga", "Tioga County"),
        ("Various", "Various"),
        ("Delaware and Fayette", "Delaware and Fayette"),
        ("Somerset County, PA; Garrett County, MD", "Somerset County, PA; Garrett County, MD"),
        ("", ""),
    ],
)
def test_counties(text: str, expected: str) -> None:
    assert pa._county(text) == expected
