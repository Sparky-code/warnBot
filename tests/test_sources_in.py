from __future__ import annotations

import datetime as dt
from pathlib import Path

import httpx
import pytest

from warnbot import fetch, store
from warnbot.sources import in_

# The department's page as fetched by warnBot on 2026-12-12, cut down to thirteen records.
FIXTURE = Path(__file__).parent / "fixtures" / "in" / "current-warn-notices.html"


def serve(monkeypatch: pytest.MonkeyPatch, answers: list[httpx.Response]) -> list[httpx.Request]:
    asked: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(request)
        return answers[len(asked) - 1]

    real = httpx.Client

    def client(**kwargs: object) -> httpx.Client:
        return real(transport=httpx.MockTransport(handler), **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(httpx, "Client", client)
    return asked


def by_company(name: str) -> list[dict[str, object]]:
    rows, _ = in_.load(None, FIXTURE)
    return [row for row in rows if row["company"] == name]


def test_indiana_records_become_rows() -> None:
    rows, origin = in_.load(None, FIXTURE)
    assert origin == str(FIXTURE)
    assert len(rows) == 12  # thirteen records, one of them only a revision's document
    assert rows[0] == {
        "state": "IN",
        "county": "",
        "notice_date": "2026-11-12",
        "processed_date": None,
        "effective_date": "2027-01-15",
        "company": "Matthew Warren, LLC",
        "layoff_closure": "Closure",
        "employees": 99,
        "address": "",
        "industry": "Manufacturing (NAICS 31-33)",
        "city": "Logansport",
        "region": None,
        "notice_ref": "Matthew Warren, LLC | 2026-11-12",
    }
    assert set(rows[0]) == {"state", *store.ROW_FIELDS, *store.EXTRA_FIELDS, "notice_ref"}


def test_two_sites_filed_on_one_day_are_one_notice() -> None:
    sites = by_company("First Brands Group, LLC")
    assert [row["city"] for row in sites] == ["Jasper", "Logansport"]
    assert len({store.notice_key(row) for row in sites}) == 1
    assert len({store.row_key(row) for row in sites}) == 2


def test_a_revision_marked_on_the_line_stays_the_same_notice() -> None:
    (row,) = by_company("US Arconic LLC")  # listed as "US Arconic LLC Revised (3/27/25)"
    assert row["notice_ref"] == "US Arconic LLC | 2025-02-05"
    assert row["employees"] == 80


def test_a_revision_listed_without_a_notice_date_is_skipped() -> None:
    rows, _ = in_.load(None, FIXTURE)
    names = [row["company"] for row in rows if str(row["company"]).startswith("Bell Techlogix")]
    assert names == ["Bell Techlogix"]  # "Bell Techlogix-Revised (11/9/20)" is all "N/A"
    assert by_company("Bell Techlogix")[0]["layoff_closure"] == "Transfer"


def test_cells_typed_by_hand_are_read_cautiously() -> None:
    (yellow,) = by_company("Yellow Corporation dba YRC Freight")
    assert yellow["employees"] is None and yellow["city"] == "Statewide"  # "All/td>"
    assert by_company("CVR Associates")[0]["employees"] == 5  # "5 in Indiana"
    assert by_company("RCF Kitchens Indiana")[0]["city"] == "Cambridge City"  # "Cambridgebr />City"
    (thermal,) = by_company("Thermal Structures, Inc.")
    assert thermal["effective_date"] == "2025-11-24"  # the first date of two ranges
    assert thermal["layoff_closure"] == "CL (Holiday)"  # not in the legend: kept as typed
    assert by_company("Navient Solutions LLC")[0]["layoff_closure"] == "Layoff"  # "L/O"
    assert by_company("Raydia Food Group")[0]["city"] == "Bloomington, Mishawaka, South Bend"
    (conduent,) = by_company("Conduent Commercial Solutions, LLC")
    assert conduent["industry"] == "Billing Services (NAICS 541219-01)"


def test_values_outside_the_fixture() -> None:
    assert in_._date("10/15/19") == "2019-10-15"
    assert in_._date("LO-1/14/2011 CL-End of 2012") == "2011-01-14"
    assert in_._date("Q1 2019") is None and in_._date("07/2010") is None
    assert in_._int("1,200") == 1200 and in_._int("4 Hoosiers") == 4
    assert in_._int("97 (in MI) 0 (in IN)") is None and in_._int("40-50") is None
    assert in_._LABEL.sub("", "DFA Dairy Brands Ice Cream, LLC-Revised (9/15/21)") == (
        "DFA Dairy Brands Ice Cream, LLC"
    )
    assert in_._clean("Tyson Foods Revised (2/19/24)/td>") == "Tyson Foods Revised (2/19/24)"


def test_the_page_is_read_in_one_request(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = serve(monkeypatch, [httpx.Response(200, content=FIXTURE.read_bytes())])
    monkeypatch.setattr(in_, "_since", lambda: dt.date(2000, 1, 1))
    rows, origin = in_.load()
    assert [str(request.url) for request in asked] == [in_.PAGE]
    assert asked[0].headers["User-Agent"] == fetch.USER_AGENT
    assert origin == in_.PAGE and len(rows) == 12


def test_a_run_keeps_only_the_window(monkeypatch: pytest.MonkeyPatch) -> None:
    serve(monkeypatch, [httpx.Response(200, content=FIXTURE.read_bytes())])
    monkeypatch.setattr(in_, "_since", lambda: dt.date(2025, 1, 1))
    rows, _ = in_.load()
    assert rows and len(rows) < 12
    assert min(row["notice_date"] for row in rows) >= "2025-01-01"


def test_a_given_address_is_read_instead(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = serve(monkeypatch, [httpx.Response(200, content=FIXTURE.read_bytes())])
    _, origin = in_.load("https://example.test/warn")
    assert [str(request.url) for request in asked] == [origin] == ["https://example.test/warn"]


def test_a_refusal_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    serve(monkeypatch, [httpx.Response(403)])
    with pytest.raises(httpx.HTTPStatusError):
        in_.load()


def test_a_page_without_the_table_is_refused() -> None:
    with pytest.raises(ValueError, match="No table"):
        in_.parse("<html><body>Not found</body></html>")


@pytest.mark.live
def test_live_indiana_list_answers() -> None:
    rows, _ = in_.load()
    assert len(rows) > 20
    assert all(row["state"] == "IN" and row["notice_ref"] for row in rows)
    assert max(row["notice_date"] for row in rows) >= "2026-01-01"
