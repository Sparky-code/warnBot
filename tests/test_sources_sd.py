from __future__ import annotations

import datetime as dt
from pathlib import Path

import httpx
import pytest

from warnbot import fetch, store
from warnbot.sources import sd

# The department's page as fetched by warnBot on 2026-12-12, cut down to the
# table and seventeen of its records.
FIXTURE = Path(__file__).parent / "fixtures" / "sd" / "warn_notices.html"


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


def test_south_dakota_records_become_rows() -> None:
    rows, origin = sd.load(None, FIXTURE)
    assert origin == str(FIXTURE)
    assert len(rows) == 17
    assert rows[3] == {
        "state": "SD",
        "county": "",
        "notice_date": "2026-02-24",  # the date the state received it
        "processed_date": None,
        "effective_date": None,
        "company": "Christ The King School",
        "layoff_closure": "",
        "employees": 31,
        "address": "",
        "industry": None,
        "city": "Sioux Falls",
        "region": None,
        "notice_ref": "Christ The King School | 2026-02-24",
    }
    assert set(rows[3]) == {"state", *store.ROW_FIELDS, *store.EXTRA_FIELDS, "notice_ref"}


def test_a_count_with_a_remark_keeps_its_leading_number() -> None:
    rows, _ = sd.load(None, FIXTURE)
    assert rows[0]["employees"] == 2  # "2 (South Dakota)", over two lines
    counts = {row["company"]: row["employees"] for row in rows}
    assert counts["Accelerate360 Distribution, LLC – Dakota Merchandising Remote Work"] == 324
    assert counts["KBR [Earth Resources Observation & Science (EROS) Data Center]"] is None
    assert counts["Verety LLC"] == 1  # "1-5"


def test_a_location_that_is_not_one_town_is_kept_as_typed() -> None:
    rows, _ = sd.load(None, FIXTURE)
    places = {row["company"]: (row["city"], row["address"]) for row in rows}
    assert places["JeniusBank (digital unit of SMBC Manubank)"] == (None, "Nationwide")
    assert places["Conduent"] == (None, "")  # "n/a"
    assert places["Republic National Distributing Company"] == (None, "Rapid City, Sioux Falls")
    assert places["EROS"] == (None, "Sioux Falls /Garretson")
    assert places["Verety LLC"] == (None, "South Dakota")
    assert places["Ideal Merchandising"] == (None, "Apollo Beach, FL")
    assert places["Bosselman Travel Center"] == ("Rapid City", "")


def test_a_date_typed_loosely_is_read() -> None:
    rows, _ = sd.load(None, FIXTURE)
    (bosselman,) = [row for row in rows if row["company"] == "Bosselman Travel Center"]
    assert bosselman["notice_date"] == "2012-01-05"  # "01/5/2012"


def test_two_towns_filed_on_one_day_are_one_notice() -> None:
    rows, _ = sd.load(None, FIXTURE)
    sites = [row for row in rows if row["company"] == "Verifications"]
    assert [row["city"] for row in sites] == ["Aberdeen", "Mitchell"]
    assert len({store.notice_key(row) for row in sites}) == 1
    assert len({store.row_key(row) for row in sites}) == 2


def test_a_later_filing_is_a_notice_of_its_own() -> None:
    rows, _ = sd.load(None, FIXTURE)
    filings = [row for row in rows if row["company"] == "Cimpl's LLC"]
    assert [row["notice_date"] for row in filings] == ["2025-05-30", "2025-03-17"]
    assert len({store.notice_key(row) for row in filings}) == 2


def test_the_notice_file_is_never_kept() -> None:
    rows, _ = sd.load(None, FIXTURE)
    assert ".pdf" in FIXTURE.read_text(encoding="utf-8")
    assert not any(".pdf" in str(value) for row in rows for value in row.values())


def test_a_run_is_one_request_and_keeps_two_years(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sd, "_since", lambda: dt.date(2025, 1, 1))
    asked = serve(monkeypatch, [httpx.Response(200, content=FIXTURE.read_bytes())])
    rows, origin = sd.load()
    assert origin == sd.PAGE and [str(request.url) for request in asked] == [sd.PAGE]
    assert asked[0].method == "GET" and asked[0].headers["user-agent"] == fetch.USER_AGENT
    # The records are not in date order: one of January 2025 sits above those of October.
    assert [row["notice_date"] for row in rows[3:6]] == ["2026-02-24", "2025-01-08", "2025-10-09"]
    assert len(rows) == 10 and min(row["notice_date"] for row in rows) == "2025-01-08"


def test_the_window_begins_the_year_before() -> None:
    year = dt.datetime.now(dt.UTC).year
    assert sd._since() == dt.date(year - 1, 1, 1)


def test_reading_everything_keeps_every_record(monkeypatch: pytest.MonkeyPatch) -> None:
    serve(monkeypatch, [httpx.Response(200, content=FIXTURE.read_bytes())])
    assert len(sd.read(None)) == 17


def test_a_refusal_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    serve(monkeypatch, [httpx.Response(403)])
    with pytest.raises(httpx.HTTPStatusError):
        sd.load()


def test_a_page_without_the_table_is_refused() -> None:
    with pytest.raises(ValueError, match="No table"):
        sd.parse("<html><body>Not found</body></html>")


def test_an_unrecognised_column_is_reported(caplog: pytest.LogCaptureFixture) -> None:
    html = FIXTURE.read_text(encoding="utf-8").replace("<strong>Location</strong>", "Town", 1)
    with caplog.at_level("WARNING"):
        rows = sd.parse(html)
    assert "town" in caplog.text
    assert len(rows) == 17 and rows[3]["city"] is None


@pytest.mark.live
def test_live_south_dakota_list_answers() -> None:
    rows = sd.read(None)
    assert len(rows) > 50
    assert all(row["state"] == "SD" and row["company"] and row["notice_ref"] for row in rows)
    floor = sd._since().isoformat()
    assert all(row["notice_date"] >= floor for row in sd.load()[0])
