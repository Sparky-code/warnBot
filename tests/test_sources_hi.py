from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from tests.conftest import Clock
from tests.web import serve, urls
from warnbot import fetch
from warnbot.sources import hi

# The pages as a GitHub runner fetched them with warnBot's user agent on
# 2026-12-22, cut down to the lists. The notices' pages have the contact
# person and their details replaced with "[removed]".
FIXTURES = Path(__file__).parent / "fixtures" / "hi"
CURRENT = FIXTURES / "warn-notices.html"
YEAR = FIXTURES / "2026-warn-notices.html"


def test_the_division_s_list_becomes_rows() -> None:
    rows, origin = hi.load(None, CURRENT)
    assert origin == str(CURRENT) and len(rows) == 19
    assert rows[0] == {
        "state": "HI",
        "county": "",
        "notice_date": "2026-12-08",
        "processed_date": None,
        "effective_date": None,
        "company": "Catalight Foundation",
        "layoff_closure": "Reduction in Operations",
        "employees": None,  # from the notice's own page
        "address": "",
        "industry": None,
        "city": None,
        "region": None,
        "notice_ref": "/wdd/warn-notices/warn-notice-catalight-foundation-reduction-in-operations/",
    }


@pytest.mark.parametrize(
    ("company", "what"),
    [
        ("Alaska Airlines Inc.", "Workforce Reduction"),  # "(Workforce Reduction)"
        ("Hawaiian Airlines", "Non-Union Workforce Reduction (Alaska Air Group, Inc. merger)"),
        ("Over Easy LLC (dbd as Easy ‘Que Restaurant)", "Restaurant Closure"),
        ("Dole Food Company Hawaii (Coffee Farm Operations)", ""),  # a site, not an event
        ("Amentum", ""),
    ],
)
def test_what_is_happening_is_taken_off_the_employer(company: str, what: str) -> None:
    rows, _ = hi.load(None, CURRENT)
    assert {r["company"]: r["layoff_closure"] for r in rows}[company] == what


def test_a_year_page_gives_the_date_and_employer_and_skips_bare_rescissions() -> None:
    rows, _ = hi.load(None, YEAR)
    assert len(rows) == 19  # 21 lines, two of them "WARN Rescinded" naming no employer
    first = rows[0]
    assert (first["notice_date"], first["company"], first["employees"]) == (
        "2026-07-31",
        "Watabe Wedding Corporation (dba Michel’s at the Colony Surf)",
        None,  # the notice is a PDF letter, never read
    )
    assert first["notice_ref"].endswith("Michels-Restaurant_WARN.pdf")
    kinds = {r["company"]: r["layoff_closure"] for r in rows}
    assert kinds["Republic National Distributing Company, LLC (RNDC)"] == "Conditional WARN"
    assert any(r["company"].startswith("UPDATE – DFS Group") for r in rows)


def test_a_notice_page_gives_hawaii_s_count() -> None:
    page = (FIXTURES / "notice-catalight.html").read_text(encoding="utf-8")
    assert hi.parse_details(page) == {"employees": 2}  # not the 81 nationwide
    page = (FIXTURES / "notice-alaska-airlines.html").read_text(encoding="utf-8")
    assert hi.parse_details(page) == {"employees": 46}  # not a site's "35 out of 428"


@pytest.mark.parametrize(
    ("section", "count"),
    [
        ("<p>Approximately 1,204 employees are affected statewide</p>", 1204),
        ("<p>Number of employees affected: 37</p>", 37),
        ("<p>To be determined</p>", None),
        ("<p>Number not included</p>", None),
        ("<p>Total employees statewide: Approximately 185</p><p>All will be terminated</p>", 185),
        ("<p>Total employees statewide: 212</p><p>Employees affected by partial closing: 3</p>", 3),
        (
            "<p>Total number of employees at the covered establishment: 80</p>"
            "<p>Approximate number of employees to be laid off or terminated: 5</p>",
            5,
        ),
        (
            "<p>Approximately 537 non-contract employees work at the affected facilities</p>"
            "<p>Approximately 13 employees are anticipated to be separated</p>"
            "<p>Corporate Headquarters: 11 out of 354 employees</p>",
            13,
        ),
    ],
)
def test_a_count_is_read_from_the_sentence(section: str, count: int | None) -> None:
    page = (
        "<h1>WARN Notice – Acme</h1><h2>Number of Affected Employees (Total)</h2>"
        f"{section}<h2>Company/Employer Information</h2>"
    )
    assert hi.parse_details(page) == {"employees": count}


def test_the_count_is_read_from_the_page_not_its_description() -> None:
    page = (FIXTURES / "notice-catalight.html").read_text(encoding="utf-8")
    head = (
        '<meta name="description" content="WARN Notice Date Department Received WARN'
        ' Number of Affected Employees (Total) Company/Employer Information Employer: ...">'
    )
    assert hi.parse_details(page.replace("<body>", f"<head>{head}</head><body>")) == {
        "employees": 2
    }


def test_a_page_that_is_not_a_notice_fails() -> None:
    with pytest.raises(ValueError):
        hi.parse_details("<h1>Just a moment...</h1>")


def test_a_pdf_notice_is_never_fetched(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = serve(monkeypatch, [])
    assert hi.details("/wdd/files/2026/03/March-17-2026-The-Odom-Corporation_WARN.pdf") == {}
    assert asked == []


def test_a_notice_page_is_fetched_with_warnbot_s_agent(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = serve(monkeypatch, FIXTURES / "notice-catalight.html")
    ref = "/wdd/warn-notices/warn-notice-catalight-foundation-reduction-in-operations/"
    assert hi.details(ref) == {"employees": 2}
    assert urls(asked) == [f"https://labor.hawaii.gov{ref}"]
    assert asked[0].headers["User-Agent"] == fetch.USER_AGENT


def test_a_run_reads_the_list_then_the_year_pages_in_the_window(
    monkeypatch: pytest.MonkeyPatch, clock: Clock
) -> None:
    clock("2026-12-22T06:30:00+00:00")
    asked = serve(monkeypatch, [CURRENT, YEAR, YEAR])
    rows, origin = hi.load(None, None)
    assert origin == hi.PAGE
    assert urls(asked) == [
        hi.PAGE,
        "https://labor.hawaii.gov/wdc/2025-warn-notices/",
        "https://labor.hawaii.gov/wdc/2026-warn-notices/",
    ]
    assert all(r.headers["User-Agent"] == fetch.USER_AGENT for r in asked)
    assert len(rows) == 19 + 2 * 19


def test_once_the_year_pages_fall_out_of_the_window_only_the_list_is_read(
    monkeypatch: pytest.MonkeyPatch, clock: Clock
) -> None:
    clock("2028-01-05T06:30:00+00:00")  # the window begins 1 January 2027
    asked = serve(monkeypatch, [CURRENT])
    rows, _ = hi.load(None, None)
    assert urls(asked) == [hi.PAGE] and rows == []  # the saved list ends in 2026


def test_a_year_page_that_fails_fails_the_run(
    monkeypatch: pytest.MonkeyPatch, clock: Clock
) -> None:
    clock("2026-12-22T06:30:00+00:00")
    serve(monkeypatch, [CURRENT, httpx.Response(404, text="<h1>404: Page Not Found</h1>")])
    with pytest.raises(httpx.HTTPStatusError):
        hi.load(None, None)
