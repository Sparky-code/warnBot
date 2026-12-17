from __future__ import annotations

import datetime as dt
import re
from pathlib import Path

import httpx
import pytest

from warnbot import fetch, store
from warnbot.sources import _pdf, id_, ms, nd, sc

# Reports as a GitHub runner fetched them on 2026-12-12 and 13, cut to a few
# pages and stripped of their document properties.
FIXTURES = Path(__file__).parent / "fixtures"
SHAPE = {"state", *store.ROW_FIELDS, *store.EXTRA_FIELDS, "notice_ref"}


def serve(monkeypatch: pytest.MonkeyPatch, answers: dict[str, bytes]) -> list[str]:
    """Answer each address with its bytes; returns the addresses asked, in order."""
    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        assert request.headers["User-Agent"] == fetch.USER_AGENT
        for end, body in answers.items():
            if str(request.url).endswith(end):
                return httpx.Response(200, content=body)
        return httpx.Response(404)

    real = httpx.Client

    def client(**kwargs: object) -> httpx.Client:
        return real(transport=httpx.MockTransport(handler), **kwargs)  # type: ignore[arg-type]

    def get(url: str, headers: dict[str, str] | None = None, **_: object) -> httpx.Response:
        with client() as http:
            return http.get(url, headers=headers)

    monkeypatch.setattr(httpx, "Client", client)
    monkeypatch.setattr(httpx, "get", get)
    for module in (id_, sc, ms):
        monkeypatch.setattr(module, "DELAY", 0)
    monkeypatch.setattr(_pdf, "since", lambda years=1: dt.date(2025, 1, 1))
    return asked


# The shared reader


def test_runs_split_a_date_printed_hard_against_text() -> None:
    assert _pdf.runs("Foster   Statewide - Multiple Counties10/29/2026   12/31/2026") == [
        "Foster",
        "Statewide - Multiple Counties",
        "10/29/2026",
        "12/31/2026",
    ]


def test_dates_and_numbers() -> None:
    assert _pdf.date("beginning 9/26/25") == "2025-09-26"
    assert _pdf.date("Pending") is None
    assert _pdf.number("120 (31 in ID)") == 120
    assert _pdf.number("(1 in ID)") == 1
    assert _pdf.number("1,250") == 1250
    assert _pdf.number("TBD") is None


def test_a_table_follows_each_pages_heading_and_joins_wrapped_cells() -> None:
    rows = _pdf.table(
        (FIXTURES / "ms" / "warn-py2025-q4.pdf").read_bytes(),
        ms.COLUMNS,
        "dated",
        re.compile(r"\d{1,2}/\d{1,2}/\d{2,4}$"),
        ms._STOP,
    )
    assert len(rows) == 6
    assert rows[0]["company"] == "Greenwood Leflore Hospital"
    assert rows[-1]["naics"].startswith("811198")  # wrapped over three lines
    assert rows[-1]["event"].replace(" ", "") == "RR-MS-2025-0022"  # no page number in it


# North Dakota


def test_north_dakota_lines_become_rows() -> None:
    rows, _ = nd.load(None, FIXTURES / "nd" / "warn-notices.pdf")
    assert len(rows) == 12
    hess = next(row for row in rows if row["company"] == "Hess Corporation")
    assert hess == {
        "state": "ND",
        "county": "",
        "notice_date": "2025-07-21",
        "processed_date": None,
        "effective_date": "2025-09-26",  # "beginning 9/26/2025"
        "company": "Hess Corporation",
        "layoff_closure": "",
        "employees": 111,
        "address": "",
        "industry": None,
        "city": "Minot",
        "region": None,
        "notice_ref": "Hess Corporation | 2025-07-21",
    }
    remote = next(row for row in rows if row["company"] == "Accelerate360 Distribution")
    assert (remote["city"], remote["address"]) == (None, "Nationwide - Remote")


def test_north_dakota_is_one_request_kept_to_the_window(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = serve(monkeypatch, {"present.pdf": (FIXTURES / "nd" / "warn-notices.pdf").read_bytes()})
    rows, origin = nd.load()
    assert asked == [nd.FILE] == [origin]
    assert rows and min(row["notice_date"] for row in rows) >= "2025-01-01"


# Idaho


def test_idaho_lines_are_read_from_the_right() -> None:
    rows, _ = id_.load(None, FIXTURES / "id" / "idaho-warn-notices.pdf")
    assert len(rows) == 44 and set(rows[0]) == SHAPE
    silgan, _, jenius, fortrex, conduent = rows[:5]
    assert (silgan["city"], silgan["employees"], silgan["effective_date"]) == (
        "Sandpoint",
        120,  # "120 (31 in ID)"
        "2027-02-06",
    )
    assert jenius["city"] is None and jenius["address"] == "277 Park Avenue, New York, NY"
    assert fortrex["company"] == "Fortrex"  # its "received ..." update is not the name
    assert conduent["employees"] == 1  # "(1 in ID)"


def test_idaho_finds_its_pdf_on_the_page(monkeypatch: pytest.MonkeyPatch) -> None:
    page = (FIXTURES / "id" / "layoff-assistance.html").read_bytes()
    pdf = (FIXTURES / "id" / "idaho-warn-notices.pdf").read_bytes()
    asked = serve(monkeypatch, {"layoff-assistance/": page, "Idaho-WARN-Notices.pdf": pdf})
    rows, origin = id_.load()
    assert asked == [id_.PAGE, origin]
    assert origin.endswith("/2026/12/Idaho-WARN-Notices.pdf")
    assert rows and min(row["notice_date"] for row in rows) >= "2025-01-01"


# South Carolina


def test_south_carolina_report_becomes_rows() -> None:
    rows, _ = sc.load(None, FIXTURES / "sc" / "warn-report-2026.pdf")
    assert len(rows) == 38 and set(rows[0]) == SHAPE
    assert rows[0]["county"] == "Spartanburg County"
    jenius = rows[1]
    assert (jenius["company"], jenius["county"], jenius["notice_date"]) == (
        "SMBC MANUBANK (JeniusBank)",
        "",  # "Statewide - Multiple Counties"
        "2026-01-08",
    )
    assert rows[-1]["company"] == "Dillard's"  # the footer is not part of it


def test_south_carolina_reads_this_year_and_last(monkeypatch: pytest.MonkeyPatch) -> None:
    page = (FIXTURES / "sc" / "layoff-notification-reports.html").read_bytes()
    pdf = (FIXTURES / "sc" / "warn-report-2026.pdf").read_bytes()
    asked = serve(monkeypatch, {"layoff-notification-reports": page, ".pdf": pdf})
    monkeypatch.setattr("warnbot.sources.sc.dt.datetime", _year(2026))
    sc.load()
    assert asked[0] == sc.PAGE
    assert [re.search(r"(20\d\d)%20South", url).group(1) for url in asked[1:]] == ["2026", "2025"]  # type: ignore[union-attr]


# Mississippi


def test_mississippi_marks_notices_below_the_threshold() -> None:
    rows, _ = ms.load(None, FIXTURES / "ms" / "warn-py2026-q1.pdf")
    conduent, morrison, hood = rows
    assert conduent["layoff_closure"] == "Closure (non-WARN)"
    assert conduent["notice_ref"] == "Conduent Commercial Solutions, LLC | 2026-06-29"
    assert morrison["notice_ref"] == "RR-MS-2026-0004"
    assert (morrison["city"], morrison["address"]) == (None, "Pascagoula and Ocean Springs")
    assert (hood["city"], hood["county"], hood["industry"]) == (
        "Wiggins",
        "Stone County",
        "NAICS 321113",
    )


def test_mississippi_reads_each_quarter_since_last_year_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page = (FIXTURES / "ms" / "warn-information.html").read_bytes()
    pdf = (FIXTURES / "ms" / "warn-py2025-q4.pdf").read_bytes()
    asked = serve(monkeypatch, {"warn-information/": page, ".pdf": pdf})
    monkeypatch.setattr("warnbot.sources.ms.dt.datetime", _year(2026))
    rows, _ = ms.load()
    reports = asked[1:]
    assert len(reports) == len(set(reports)) == 7  # Jan-Mar 2025 to Jul-Sep 2026
    assert len(rows) == 6  # the same notices in every file are kept once


def test_mississippi_says_when_mdes_is_offline(monkeypatch: pytest.MonkeyPatch) -> None:
    # the notice a GitHub runner got in place of the page on 2026-12-17, shortened
    page = (FIXTURES / "ms" / "services-offline.html").read_bytes()
    asked = serve(monkeypatch, {"warn-information/": page})
    with pytest.raises(ValueError, match="MDES site offline"):
        ms.load()
    assert asked == [ms.PAGE]


def _year(year: int) -> type[dt.datetime]:
    class Fixed(dt.datetime):
        @classmethod
        def now(cls, tz: dt.tzinfo | None = None) -> Fixed:
            return cls(year, 12, 13, tzinfo=tz)

    return Fixed


@pytest.mark.live
@pytest.mark.parametrize("module", [nd, id_, sc, ms], ids=lambda m: m.STATE)
def test_live_report_answers(module: object) -> None:
    rows, _ = module.load()  # type: ignore[attr-defined]
    assert rows and all(row["state"] == module.STATE for row in rows)  # type: ignore[attr-defined]
