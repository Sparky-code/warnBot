from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from warnbot import store
from warnbot.sources import il

# One answer of the IEBS search as read on 2026-12-12, cut down to eight
# records; the Rapid Response staff names are replaced.
FIXTURE = Path(__file__).parent / "fixtures" / "il" / "search-warn.json"


def serve(monkeypatch: pytest.MonkeyPatch, answers: list[Any]) -> list[dict[str, Any]]:
    """Answer each search with the next payload; returns the bodies asked for."""
    asked: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(json.loads(request.content))
        return httpx.Response(200, json=answers[len(asked) - 1])

    real = httpx.Client

    def client(**kwargs: object) -> httpx.Client:
        return real(transport=httpx.MockTransport(handler), **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(httpx, "Client", client)
    monkeypatch.setattr(il, "PAUSE", 0)
    return asked


def record(ref: str, **fields: Any) -> dict[str, Any]:
    return {
        "IebsId": ref,
        "LocationName": f"Company {ref}",
        "InitialReportDate": "2026-12-01T00:00:00",
        "WarnNotice": True,
        "LayoffCount": 10,
        **fields,
    }


def test_illinois_records_become_a_row_per_scheduled_layoff() -> None:
    rows, origin = il.load(None, FIXTURE)
    assert origin == str(FIXTURE)
    first = [row for row in rows if row["notice_ref"] == "20251104001"]
    assert first == [
        {
            "state": "IL",
            "county": "",
            "notice_date": "2025-11-03",  # the first report, not the last
            "processed_date": None,
            "effective_date": date,
            "company": "Norvax, LLC/GoHealth, LLC",
            "layoff_closure": "Plant Closure",
            "employees": workers,
            "address": "222 W Merchandise Mart Plaza #1750 Chicago, IL 60654",
            "industry": "Finance and Insurance",
            "city": "Chicago",
            "region": "LWIA 7",
            "notice_ref": "20251104001",
        }
        for date, workers in (("2026-01-02", 487), ("2026-11-05", 111))
    ]
    assert set(first[0]) == {"state", *store.ROW_FIELDS, *store.EXTRA_FIELDS, "notice_ref"}


def test_a_notices_rows_add_up_to_the_agencys_figure() -> None:
    rows, _ = il.load(None, FIXTURE)
    granite = [row for row in rows if row["notice_ref"] == "20150123001"]
    assert len(granite) == 13
    assert sum(row["employees"] or 0 for row in granite) == 1562  # the record's RevisedCount
    assert [row["employees"] for row in granite if row["effective_date"] == "2015-05-01"] == [None]


def test_each_site_of_a_filing_is_its_own_notice() -> None:
    rows, _ = il.load(None, FIXTURE)
    sites = [row for row in rows if row["company"].startswith("Cardiovascular Institute")]
    assert {row["notice_ref"] for row in sites} == {"20261104003", "20261104004", "20261104006"}
    assert len({store.notice_key(row) for row in sites}) == 3


def test_a_record_without_scheduled_layoffs_uses_its_own_date_and_count() -> None:
    rows, _ = il.load(None, FIXTURE)
    (row,) = [row for row in rows if row["notice_ref"] == "20240318001"]
    assert row["employees"] == 70  # RevisedCount is 0 here: unknown, not zero
    assert row["region"] == "LWIA 13"


def test_records_marked_as_having_no_warn_notice_are_skipped() -> None:
    rows, _ = il.load(None, FIXTURE)
    assert not [row for row in rows if row["company"] == "Compass Group"]


def test_a_site_outside_illinois_has_no_area() -> None:
    rows, _ = il.load(None, FIXTURE)
    assert {row["region"] for row in rows if row["notice_ref"] == "20260112001"} == {None}


def test_no_staff_name_is_stored() -> None:
    rows, _ = il.load(None, FIXTURE)
    assert "Placeholder" not in json.dumps(rows)


def test_records_missing_an_id_a_name_or_a_date_are_skipped() -> None:
    found = [
        record("1"),
        record("", LocationName="No ID"),
        record("3", LocationName=" "),
        record("4", InitialReportDate=None),
    ]
    assert [row["notice_ref"] for row in il.parse(found)] == ["1"]


def test_an_answer_of_another_shape_is_refused() -> None:
    with pytest.raises(ValueError, match="no 'Layoffs'"):
        il.records({"error": "nope"})
    with pytest.raises(ValueError, match="no longer has field"):
        il.parse([{"Id": 1, "Name": "renamed"}])


def test_the_search_is_read_page_by_page(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(il, "PAGE_SIZE", 2)
    asked = serve(
        monkeypatch,
        [
            {"Total": 3, "Layoffs": [record("1"), record("2")]},
            {"Total": 3, "Layoffs": [record("3")]},
        ],
    )
    rows, origin = il.load()
    assert origin == il.SEARCH
    assert [row["notice_ref"] for row in rows] == ["1", "2", "3"]
    assert [(body["skip"], body["take"]) for body in asked] == [(0, 2), (2, 2)]
    assert asked[0]["search"] == "" and asked[0]["statuses"] == []
    # Only records reported since 1 January of the year before are asked for.
    year = dt.datetime.now(dt.UTC).year - 1
    assert {body["lastDateReportedStart"] for body in asked} == {f"{year}-01-01"}


def test_the_whole_list_can_be_read(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = serve(monkeypatch, [{"Total": 1, "Layoffs": [record("1")]}])
    assert len(il.search(il.SEARCH, None)) == 1
    assert asked[0]["lastDateReportedStart"] is None


def test_a_short_read_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(il, "PAGE_SIZE", 2)
    serve(
        monkeypatch,
        [
            {"Total": 4, "Layoffs": [record("1"), record("2")]},
            {"Total": 4, "Layoffs": [record("2")]},
        ],
    )
    with pytest.raises(ValueError, match="said 4 records but gave 2"):
        il.load()


@pytest.mark.live
def test_live_illinois_search_answers() -> None:
    rows, _ = il.load()
    assert len(rows) > 50
    assert all(row["state"] == "IL" and row["notice_ref"] for row in rows)
