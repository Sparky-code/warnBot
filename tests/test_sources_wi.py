from __future__ import annotations

import datetime as dt
from pathlib import Path

import httpx
import pytest

from warnbot import store
from warnbot.sources import wi

# The 2026 page as fetched by warnBot on 2026-12-12, cut down to seven months
# and twenty-five records.
FIXTURE = Path(__file__).parent / "fixtures" / "wi" / "layoff-notices-2026.html"


def serve(monkeypatch: pytest.MonkeyPatch, answers: list[httpx.Response]) -> list[str]:
    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        return answers[len(asked) - 1]

    real = httpx.Client

    def client(**kwargs: object) -> httpx.Client:
        return real(transport=httpx.MockTransport(handler), **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(httpx, "Client", client)
    monkeypatch.setattr(wi, "DELAY", 0)
    return asked


def rows_of(ref: str) -> list[dict[str, object]]:
    rows, _ = wi.load(None, FIXTURE)
    return [row for row in rows if row["notice_ref"] == ref]


def test_wisconsin_records_become_rows() -> None:
    rows, origin = wi.load(None, FIXTURE)
    assert origin == str(FIXTURE)
    assert len(rows) == 25
    assert rows[0] == {
        "state": "WI",
        "county": "Milwaukee County",
        "notice_date": "2026-12-09",
        "processed_date": "2026-12-09",  # the one date published
        "effective_date": "2027-02-09",
        "company": "Wantable, Inc.",
        "layoff_closure": "Facility Closure",
        "employees": 196,
        "address": "",
        "industry": "Clothing and Clothing Accessories Retailers",
        "city": "Milwaukee",
        "region": "Milwaukee",
        "notice_ref": "2026120902",  # the number of the notice's file
    }
    assert set(rows[0]) == {"state", *store.ROW_FIELDS, *store.EXTRA_FIELDS, "notice_ref"}
    assert len({store.notice_key(row) for row in rows}) == 16
    assert len({store.row_key(row) for row in rows}) == 25


def test_the_pointers_to_updated_notices_are_not_records() -> None:
    rows, _ = wi.load(None, FIXTURE)
    # November points back to Midwest Energy's notice of March; only March has it.
    dates = [r["notice_date"] for r in rows if r["company"] == "Midwest Energy Resources Co."]
    assert dates == ["2026-03-03", "2026-11-04"]


def test_two_sites_in_one_file_are_one_notice() -> None:
    sites = rows_of("2026032701")
    assert [row["city"] for row in sites] == ["Palmyra", "Whitewater"]
    assert [row["employees"] for row in sites] == [55, 32]
    assert len({store.notice_key(row) for row in sites}) == 1
    assert len({store.row_key(row) for row in sites}) == 2


def test_the_departments_note_is_left_out_of_the_company() -> None:
    assert {row["company"] for row in rows_of("2026032701")} == {"Daybreak Foods, Inc."}
    assert [row["company"] for row in rows_of("2026081201")] == ["Durr CTS, Inc."]


def test_an_update_is_a_further_row_of_its_original() -> None:
    filings = rows_of("2026052901")
    assert {row["company"] for row in filings} == {
        "Sparhawk Trucking Inc. / Sparhawk Truck and Trailer Inc."
    }
    assert [row["notice_date"] for row in filings] == ["2026-05-29", "2026-07-30", "2026-09-08"]
    assert [row["employees"] for row in filings] == [None, 77, 74]  # 'Unknown', '77 (+77)'
    assert [row["layoff_closure"] for row in filings] == [
        "",  # 'Unknown'
        "Update 1: Change to Layoff Schedule, Change to Number of Affected Workers",
        "Update 2: Change to Layoff Schedule, Change to Number of Affected Workers",
    ]
    assert len({store.notice_key(row) for row in filings}) == 1
    assert len({store.row_key(row) for row in filings}) == 3


def test_an_update_finds_its_original_despite_the_spelling() -> None:
    filings = rows_of("2026042001")
    assert [row["company"] for row in filings] == ["UnityPoint Health", "Unity Point Health"]
    assert [row["employees"] for row in filings] == [25, 3]  # '3 (-22)'


def test_an_update_without_its_original_keeps_its_own_number() -> None:
    page = FIXTURE.read_text(encoding="utf-8")
    start = page.index('<tr><td><a href="/sites/default/files/2026-05/2026042001.pdf">')
    rows = wi.parse(page[:start] + page[page.index("<tr>", start + 1) :])
    assert [r["notice_ref"] for r in rows if r["company"] == "Unity Point Health"] == ["2026052001"]


def test_a_revision_is_an_update() -> None:
    assert wi._label("Air Wisconsin Airlines LLC (MKE Hangar) - Revision 1") == (
        "Air Wisconsin Airlines LLC (MKE Hangar)",
        "1",
    )
    assert wi._label("UPDATE 2 - Ahlstrom Mosinee LLC") == ("Ahlstrom Mosinee LLC", "2")
    assert wi._label("M.M.D., LLC d/b/a The Allstaff Group") == (
        "M.M.D., LLC d/b/a The Allstaff Group",
        None,
    )


def test_unknown_places_are_left_empty() -> None:
    (row,) = rows_of("2026120501")
    assert (row["city"], row["county"], row["region"], row["address"]) == (None, "", None, "")
    remote = rows_of("2026080401")[1]
    assert (remote["city"], remote["address"]) == (None, "Unknown - Remote Employees")
    assert rows_of("2026022701")[0]["employees"] is None  # 'TBD'
    assert rows_of("2026111001")[0]["effective_date"] is None  # 'Unknown'


def test_this_year_and_last_are_read(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = serve(monkeypatch, [httpx.Response(200, content=FIXTURE.read_bytes())] * 2)
    rows, origin = wi.load()
    year = dt.datetime.now(dt.UTC).year
    assert asked == [wi.PAGE, f"{wi.PAGE}/{year - 1}"]
    assert origin == wi.PAGE and len(rows) == 50


def test_a_missing_page_for_last_year_is_passed_over(monkeypatch: pytest.MonkeyPatch) -> None:
    serve(monkeypatch, [httpx.Response(200, content=FIXTURE.read_bytes()), httpx.Response(404)])
    rows, origin = wi.load()
    assert len(rows) == 25 and origin == wi.PAGE


def test_a_refused_request_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    serve(monkeypatch, [httpx.Response(403)])
    with pytest.raises(httpx.HTTPStatusError):
        wi.load()


def test_a_given_address_is_the_only_one_read(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = serve(monkeypatch, [httpx.Response(200, content=FIXTURE.read_bytes())])
    rows, origin = wi.load("https://example.test/notices")
    assert asked == ["https://example.test/notices"] and origin == asked[0] and len(rows) == 25


def test_a_page_without_the_table_is_refused() -> None:
    with pytest.raises(ValueError, match="No table"):
        wi.parse("<html><body>Not found</body></html>")


@pytest.mark.live
def test_live_wisconsin_notices_answer() -> None:
    rows, _ = wi.load()
    assert len(rows) > 20
    assert all(row["state"] == "WI" and row["notice_ref"] for row in rows)
