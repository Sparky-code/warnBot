from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

import pytest

from warnbot.sources import fl

# Five real records from reactwarn.floridajobs.org's 2026 list, with the page's own markup.
FIXTURE = Path(__file__).parent / "fixtures" / "fl" / "records-2026.html"
PAGE = FIXTURE.read_text(encoding="utf-8")
PELLA_DATE = "<td>12-04-26</td>"
EMPTY_YEAR = (
    '<div id="DivGrid"><div><label for="No__Record_s__found">'
    "No, Record(s) found</label></div></div>"
)


def write(tmp_path: Path, html: str) -> Path:
    path = tmp_path / "fl.html"
    path.write_text(html, encoding="utf-8")
    return path


def test_florida_records_become_rows() -> None:
    rows, origin = fl.load(None, FIXTURE)
    assert origin == str(FIXTURE)
    assert len(rows) == 5
    assert rows[0] == {
        "state": "FL",
        "county": "",
        "notice_date": "2026-12-04",
        "processed_date": None,
        "effective_date": "2026-12-03",
        "company": "Pella’s CWS-SF LLC",
        "layoff_closure": "",
        "employees": 75,
        "address": "8501 NW 90th Street, MEDLEY, FL 33166",
        "industry": "Manufacturing",
        "city": "MEDLEY",
        "region": None,
        "notice_ref": "Pella’s CWS-SF LLC | 2026-12-04",
    }


def test_florida_keeps_the_first_day_of_a_layoff_period() -> None:
    assembly = fl.parse(PAGE)[1]
    assert assembly["company"] == "Assembly Components Group/FRS."
    assert assembly["effective_date"] == "2027-01-25"  # "01-25-27 thru 07-31-27"


def test_florida_addresses_join_their_lines() -> None:
    by_company = {r["company"]: r for r in fl.parse(PAGE)}
    cayuga = by_company["Cayuga Home for Children, dba Cayuga Centers"]
    assert cayuga["address"] == "3081 E Commercial BLVD, STE 202 & 204, FORT LAUDERDALE, FL 33308"
    assert cayuga["city"] == "FORT LAUDERDALE"
    # A line the agency ended with a comma does not leave a doubled one.
    assert by_company["Sanitas Medical Centers"]["address"] == (
        "7342 W Commercial Blvd, LAUDERHILL, FL 33319"
    )
    # The agency's own placeholder for a filing that covers several sites.
    assert by_company["Convey Health Solutions"]["city"] == "MULTIPLE LOCATIONS"


def test_florida_skips_records_without_a_company_or_a_notification_date() -> None:
    assert PAGE.count(PELLA_DATE) == 1
    no_date = PAGE.replace(PELLA_DATE, "<td></td>")
    no_company = PAGE.replace("<b>Convey Health Solutions</b> </br>", "")
    no_company = no_company.replace(
        "100 SE 3rd Ave, Suite 2600 (26th Floor), Fort Lauderdale</br></br>"
        "MULTIPLE LOCATIONS, FL, 33394",
        "",
    )
    assert fl.parse(no_date)[0]["company"] == "Assembly Components Group/FRS."
    assert len(fl.parse(no_date)) == 4
    assert "Convey Health Solutions" not in [r["company"] for r in fl.parse(no_company)]
    assert len(fl.parse(no_company)) == 4


def test_florida_reports_an_unrecognised_column(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    html = PAGE.replace(
        "    </thead>", '<th scope="col"><a href="#">LWDB</a></th>\n    </thead>'
    ).replace("<td>Manufacturing</td>", "<td>Manufacturing</td><td>10</td>")
    # The new heading lands after "Attachment", so the known columns still line up.
    with caplog.at_level("WARNING", logger="warnbot.sources.fl"):
        rows, _ = fl.load(None, write(tmp_path, html))
    assert "LWDB" in caplog.text
    assert rows[0]["industry"] == "Manufacturing"


def test_florida_refuses_a_page_without_the_notice_table(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="No notice table"):
        fl.load(None, write(tmp_path, "<html><body>Please enable JavaScript</body></html>"))


def test_florida_refuses_a_table_without_its_key_columns() -> None:
    with pytest.raises(ValueError, match=r"lacks column.*State Notification Date"):
        fl.parse(PAGE.replace("State Notification Date</a>", "Received</a>"))


def test_florida_reads_a_year_without_notices_as_empty() -> None:
    assert fl.parse(EMPTY_YEAR) == []
    assert fl.found(EMPTY_YEAR) is None


def test_florida_reads_the_paging_links_and_the_record_count() -> None:
    assert fl.pages(PAGE) == 3
    assert fl.found(PAGE) == 226
    assert fl.pages(EMPTY_YEAR) == 1


def one_page(count: int, pages: int) -> str:
    """The fixture, saying its list has this many notices on this many pages."""
    html = PAGE.replace("| 226 <label", f"| {count} <label")
    if pages == 1:
        start, end = html.index("<tfoot>"), html.index("</tfoot>") + len("</tfoot>")
        html = html[:start] + html[end:]
    return html


def test_florida_follows_every_page_of_a_year(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[tuple[str, dict[str, Any] | None]] = []

    def get(_client: object, url: str, params: dict[str, Any] | None = None) -> str:
        asked.append((url, params))
        return one_page(15, 3)

    monkeypatch.setattr(fl, "_get", get)
    monkeypatch.setattr(fl, "PAUSE", 0)
    url = f"{fl.LIST}?year=2026"
    rows, origin = fl.load(url)
    assert origin == url
    assert len(rows) == 15
    assert asked == [
        (url, None),
        (fl.LIST, {"year": "2026", "page": 2}),
        (fl.LIST, {"year": "2026", "page": 3}),
    ]


def test_florida_reads_last_year_and_this_year(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[str] = []

    def get(_client: object, url: str, params: dict[str, Any] | None = None) -> str:
        asked.append(url)
        return one_page(5, 1)

    monkeypatch.setattr(fl, "_get", get)
    monkeypatch.setattr(fl, "PAUSE", 0)
    rows, origin = fl.load()
    assert origin == fl.LIST
    assert len(rows) == 10
    year = dt.date.today().year
    assert asked == [f"{fl.LIST}?year={year - 1}", f"{fl.LIST}?year={year}"]


def test_florida_refuses_pages_that_do_not_add_up(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fl, "_get", lambda _c, _u, _p=None: one_page(226, 1))
    with pytest.raises(ValueError, match="says it has 226 notices, but its pages held 5"):
        fl.load(f"{fl.LIST}?year=2026")
