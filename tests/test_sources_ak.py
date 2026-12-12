from __future__ import annotations

import datetime as dt
from pathlib import Path

import httpx
import pytest

from warnbot import fetch, store
from warnbot.sources import ak

# The department's page as fetched by warnBot on 2026-12-12, cut down to the
# table and fifteen of its records; the template record in a comment is the page's own.
FIXTURE = Path(__file__).parent / "fixtures" / "ak" / "warn_notices.html"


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


def test_alaska_records_become_rows() -> None:
    rows, origin = ak.load(None, FIXTURE)
    assert origin == str(FIXTURE)
    assert len(rows) == 14  # the rule, the template in a comment and the empty last line are not
    assert rows[1] == {
        "state": "AK",
        "county": "",
        "notice_date": "2025-06-02",  # "6/2/25"
        "processed_date": None,
        "effective_date": "2025-06-30",
        "company": "Chugach Training & Educational Solutions, LLC (CTESL)",
        "layoff_closure": "Loss of Contract",
        "employees": 110,
        "address": "",
        "industry": None,
        "city": "Palmer",
        "region": None,
        "notice_ref": "Chugach Training & Educational Solutions, LLC (CTESL) | 2025-06-02",
    }
    assert set(rows[1]) == {"state", *store.ROW_FIELDS, *store.EXTRA_FIELDS, "notice_ref"}


def test_dates_are_read_in_each_form() -> None:
    rows, _ = ak.load(None, FIXTURE)
    by_company = {row["company"]: row for row in rows}
    assert by_company["RNDC Shared Services LLC"]["notice_date"] == "2026-07-06"  # "07/06/26"
    assert by_company["Natural Fiber Welding, Inc."]["notice_date"] == "2024-12-10"  # 12/10/2024
    (ravn,) = [row for row in rows if row["company"].startswith("RavnAir")]
    assert ravn["notice_date"] == "2020-09-30"  # "9/30/20*"
    # "Begins 7/7/25 and will be staggered until official closure on 11/30/25"
    assert by_company["Vigor Alaska, LLC"]["effective_date"] == "2025-07-07"
    assert by_company["David's Bridal"]["effective_date"] is None  # "June-August 2023"
    assert by_company["Agrium U.S. Inc. Kenai Nitrogen Operations"]["effective_date"] is None


def test_a_count_in_words_keeps_its_number() -> None:
    rows, _ = ak.load(None, FIXTURE)
    counts = {row["company"]: row["employees"] for row in rows}
    assert counts["Natural Fiber Welding, Inc."] == 1  # "1 Alaska Worker"
    assert counts["Yukon-Kuskokwim Health Corporation"] == 300  # "Up to 300"
    assert counts["American Nursery Services, Inc."] is None  # "TBA"
    assert max(count or 0 for count in counts.values()) == 1234  # "1,234"


def test_a_location_that_is_not_one_town_is_kept_as_typed() -> None:
    rows, _ = ak.load(None, FIXTURE)
    by_company = {row["company"]: row for row in rows}
    student = by_company["First Student"]
    assert (student["city"], student["county"]) == (None, "Matanuska-Susitna Borough")
    aleut = by_company["Aleut O&M Services, LLC"]
    assert (aleut["city"], aleut["address"]) == ("Clear", "")  # "Clear, AK"
    health = by_company["Yukon-Kuskokwim Health Corporation"]
    assert health["city"] is None
    assert health["address"] == "Bethel and other Y-K Delta communities"


def test_three_stores_filed_on_one_day_are_one_notice() -> None:
    rows, _ = ak.load(None, FIXTURE)
    stores = [row for row in rows if row["company"] == "Sam’s Club"]
    assert [(row["city"], row["address"]) for row in stores] == [
        ("Fairbanks", ""),
        (None, "Anchorage on Muldoon Road"),
        (None, "Anchorage on Old Seward Hwy."),
    ]
    assert len({store.notice_key(row) for row in stores}) == 1
    assert len({store.row_key(row) for row in stores}) == 3


def test_the_notice_file_is_never_kept() -> None:
    rows, _ = ak.load(None, FIXTURE)
    assert ".pdf" in FIXTURE.read_text(encoding="utf-8")
    assert not any(".pdf" in str(value) for row in rows for value in row.values())


def test_a_run_is_one_request_and_keeps_two_years(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ak, "_since", lambda: dt.date(2025, 1, 1))
    # As the site sends it: a byte order mark first, no charset in the headers.
    page = b"\xef\xbb\xbf" + FIXTURE.read_bytes()
    asked = serve(
        monkeypatch, [httpx.Response(200, content=page, headers={"content-type": "text/html"})]
    )
    rows, origin = ak.load()
    assert origin == ak.PAGE and [str(request.url) for request in asked] == [ak.PAGE]
    assert asked[0].method == "GET" and asked[0].headers["user-agent"] == fetch.USER_AGENT
    assert [row["notice_date"] for row in rows] == ["2026-07-06", "2025-06-02", "2025-05-07"]


def test_the_window_begins_the_year_before() -> None:
    year = dt.datetime.now(dt.UTC).year
    assert ak._since() == dt.date(year - 1, 1, 1)


def test_reading_everything_keeps_every_record(monkeypatch: pytest.MonkeyPatch) -> None:
    serve(monkeypatch, [httpx.Response(200, content=FIXTURE.read_bytes())])
    assert len(ak.read(None)) == 14


def test_a_refusal_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    serve(monkeypatch, [httpx.Response(403)])
    with pytest.raises(httpx.HTTPStatusError):
        ak.load()


def test_a_page_without_the_table_is_refused() -> None:
    with pytest.raises(ValueError, match="No table"):
        ak.parse("<html><body>Not found</body></html>")


def test_an_unrecognised_column_is_reported(caplog: pytest.LogCaptureFixture) -> None:
    html = FIXTURE.read_text(encoding="utf-8").replace(">Notes</td>", ">Remarks</td>", 1)
    with caplog.at_level("WARNING"):
        rows = ak.parse(html)
    assert "remarks" in caplog.text
    assert len(rows) == 14 and rows[1]["layoff_closure"] == ""


@pytest.mark.live
def test_live_alaska_list_answers() -> None:
    rows = ak.read(None)
    assert len(rows) > 50
    assert all(row["state"] == "AK" and row["company"] and row["notice_ref"] for row in rows)
    floor = ak._since().isoformat()
    assert all(row["notice_date"] >= floor for row in ak.load()[0])
