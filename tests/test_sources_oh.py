from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from tests.conftest import Clock
from warnbot import store
from warnbot.sources import oh

FIXTURE = Path(__file__).parent / "fixtures" / "oh" / "2026-warn-notice.csv"


def test_ohio_records_become_rows() -> None:
    rows, origin = oh.load(None, FIXTURE)
    assert origin == str(FIXTURE)
    assert len(rows) == 5  # the record without a received date is skipped
    assert rows[2] == {
        "state": "OH",
        "county": "Wayne County",
        "notice_date": "2026-11-18",
        "processed_date": None,
        "effective_date": "2027-03-12",
        "company": "Morgan Truck Body, LLC",
        "layoff_closure": "Closure",
        "employees": 73,
        "address": "",
        "industry": None,
        "city": "Orrville",
        "region": None,
        "notice_ref": "Morgan Truck Body, LLC | 2026-11-18",
    }
    assert set(rows[0]) == {"state", *store.ROW_FIELDS, *store.EXTRA_FIELDS, "notice_ref"}


def test_ohio_unknowns_are_left_blank() -> None:
    rows, _ = oh.load(None, FIXTURE)
    catalight, sinter = rows[0], rows[1]
    assert (catalight["city"], catalight["county"]) == (None, "")  # "Unknown/Unknown"
    assert sinter["company"] == "American Fine Sinter Co, Ltd."  # trailing space in the file
    assert sinter["employees"] is None  # "Unknown"


def test_an_update_is_named_like_the_notice_it_updates() -> None:
    rows, _ = oh.load(None, FIXTURE)
    update = rows[3]
    assert update["company"] == "UPDATE National Distribution Centers"
    assert update["notice_ref"] == "National Distribution Centers | 2026-11-17"
    assert oh._UPDATE.sub("", "UPDATE 2 Republic National") == "Republic National"


def test_the_phone_number_is_never_kept() -> None:
    rows, _ = oh.load(None, FIXTURE)
    assert not any("555" in str(value) for row in rows for value in row.values())


def test_ohio_reports_an_unrecognised_column(caplog: pytest.LogCaptureFixture) -> None:
    text = "Company,Date Received,NAICS\nAcme,1/2/2026,62\n"
    with caplog.at_level("WARNING", logger="warnbot.sources.oh"):
        [row] = oh.parse(text)
    assert row["company"] == "Acme"
    assert "naics" in caplog.text


def test_ohio_refuses_a_file_without_its_header() -> None:
    with pytest.raises(ValueError, match="No header row"):
        oh.parse("<html>404 Page not found</html>")
    with pytest.raises(ValueError, match="date received"):
        oh.parse("Company,City/County\nAcme,Columbus/Franklin\n")


def test_in_january_the_year_before_is_read(monkeypatch: pytest.MonkeyPatch, clock: Clock) -> None:
    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        if len(asked) == 1:
            return httpx.Response(404)
        return httpx.Response(200, content=FIXTURE.read_bytes())

    real = httpx.Client

    def client(**kwargs: object) -> httpx.Client:
        return real(transport=httpx.MockTransport(handler), **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(httpx, "Client", client)
    clock("2027-01-04T06:00:00+00:00")
    rows, origin = oh.load()
    assert len(rows) == 5
    assert asked == [oh.FILE.format(year=2027), oh.FILE.format(year=2026)]
    assert origin == asked[1]
