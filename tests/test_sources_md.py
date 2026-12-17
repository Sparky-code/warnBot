from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from tests.conftest import Clock
from warnbot import store
from warnbot.sources import md

# The department's pages as fetched by warnBot on 2026-12-12, cut down to a few records.
FIXTURES = Path(__file__).parent / "fixtures" / "md"
CURRENT = FIXTURES / "warn.html"
EARLIER = FIXTURES / "warn2025.html"  # its headings are plain cells, not <th>


def serve(monkeypatch: pytest.MonkeyPatch, answers: list[httpx.Response]) -> list[str]:
    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        return answers[len(asked) - 1]

    real = httpx.Client

    def client(**kwargs: object) -> httpx.Client:
        return real(transport=httpx.MockTransport(handler), **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(httpx, "Client", client)
    monkeypatch.setattr(md, "DELAY", 0)
    return asked


def test_maryland_records_become_rows() -> None:
    rows, origin = md.load(None, CURRENT)
    assert origin == str(CURRENT)
    assert len(rows) == 8
    assert rows[1] == {
        "state": "MD",
        "county": "",
        "notice_date": "2026-12-03",
        "processed_date": None,
        "effective_date": "2027-02-01",  # the first date of "02/01/2027 - 06/01/2027"
        "company": "Enterprise Community Partners, Inc.",
        "layoff_closure": "Mass Layoff - No Recall",
        "employees": 292,
        "address": "20 Hollins Street, Suite 202 Baltimore, MD 21201",
        "industry": "NAICS 813319",
        "city": None,
        "region": "Baltimore City",
        "notice_ref": "Enterprise Community Partners, Inc. | 2026-12-03",
    }
    assert set(rows[1]) == {"state", *store.ROW_FIELDS, *store.EXTRA_FIELDS, "notice_ref"}


def test_a_count_with_a_remark_keeps_its_number() -> None:
    rows, _ = md.load(None, CURRENT)
    assert rows[0]["employees"] == 1  # "1 (Remote worker in MD)"
    assert rows[0]["region"] == "Statewide"


def test_notes_are_left_out_of_the_type() -> None:
    rows, _ = md.load(None, CURRENT)
    kinds = {row["company"]: row["layoff_closure"] for row in rows}
    assert kinds["Full Steam Staffing, LLC"] == "Temporary Mass Layoff"
    assert kinds["United Air Temp, Air Conditioning and Heating, LLC"] == "Mass Layoff - No Recall"


def test_an_earlier_years_page_reads_the_same() -> None:
    rows, _ = md.load(None, EARLIER)
    assert [row["company"] for row in rows[:2]] == ["Lineage", "Federal Express Corporation"]
    assert rows[0]["notice_date"] == "2025-01-03"
    by_company = {row["company"]: row for row in rows}
    assert by_company["Spirit Airlines, BWI"]["effective_date"] is None  # typed "01/301/2026"
    (penney,) = [row for row in rows if "JC Penney" in row["company"]]
    assert penney["layoff_closure"] == "Plant Closure (rescinded)"


def test_a_run_reads_this_year_and_last(monkeypatch: pytest.MonkeyPatch, clock: Clock) -> None:
    asked = serve(
        monkeypatch,
        [
            httpx.Response(200, content=CURRENT.read_bytes()),
            httpx.Response(200, content=EARLIER.read_bytes()),
        ],
    )
    clock("2027-01-04T06:00:00+00:00")
    rows, origin = md.load()
    assert origin == md.PAGE
    assert asked == [md.PAGE, md.EARLIER.format(year=2026)]
    assert len(rows) == 8 + 5


def test_a_missing_earlier_page_is_passed_over(monkeypatch: pytest.MonkeyPatch) -> None:
    serve(monkeypatch, [httpx.Response(200, content=CURRENT.read_bytes()), httpx.Response(404)])
    assert len(md.load()[0]) == 8


def test_a_page_without_the_table_is_refused() -> None:
    with pytest.raises(ValueError, match="No table"):
        md.parse("<html><body>Access denied</body></html>")


@pytest.mark.live
def test_live_maryland_log_answers() -> None:
    rows, _ = md.load()
    assert len(rows) > 50
    assert all(row["state"] == "MD" and row["company"] for row in rows)
