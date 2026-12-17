from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from tests.conftest import make_report, row
from warnbot import sources


def test_california_rows_carry_their_state(tmp_path: Path) -> None:
    path = tmp_path / "report.xlsx"
    path.write_bytes(make_report([row("Acme Corp", "2026-12-01", "2027-02-01", 25)]))
    rows, origin = sources.get("ca").load(None, path)
    assert origin == str(path)
    assert [r["state"] for r in rows] == ["CA"]


def test_a_state_without_a_source_is_refused() -> None:
    with pytest.raises(ValueError, match="No source for state 'ZZ'"):
        sources.get("ZZ")


# Records as data.texas.gov returns them (dataset 8w53-c4f6).
TEXAS = [
    {
        "notice_date": "2026-12-08T00:00:00.000",
        "job_site_name": "Summit BHC Egypt, LLC-Great Oaks  Recovery Center",
        "county_name": "Wharton",
        "wda_name": "Gulf Coast WDA",
        "total_layoff_number": "53",
        "layoff_date": "2026-12-31T00:00:00.000",
        "wfdd_received_date": "2026-12-09T00:00:00.000",
        "city_name": "Egypt",
    },
    {
        "notice_date": "2026-11-23T00:00:00.000",
        "job_site_name": "CPC Special Logistics West, LLC",
        "county_name": "Ellis",
        "total_layoff_number": "153",
        "city_name": "Waxahachie",
    },
    {"job_site_name": "No Date Inc", "county_name": "Travis"},
    {"notice_date": "2026-11-01T00:00:00.000", "county_name": "Travis"},
]


def write_texas(tmp_path: Path, records: object = TEXAS) -> Path:
    path = tmp_path / "tx.json"
    path.write_text(json.dumps(records), encoding="utf-8")
    return path


def test_texas_records_become_rows(tmp_path: Path) -> None:
    rows, origin = sources.get("TX").load(None, write_texas(tmp_path))
    assert origin.endswith("tx.json")
    assert len(rows) == 2  # records without a site name or a notice date are skipped
    assert rows[0] == {
        "state": "TX",
        "county": "Wharton County",
        "notice_date": "2026-12-08",
        "processed_date": "2026-12-09",
        "effective_date": "2026-12-31",
        "company": "Summit BHC Egypt, LLC-Great Oaks Recovery Center",
        "layoff_closure": "",
        "employees": 53,
        "address": "",
        "industry": None,
        "city": "Egypt",
        "region": "Gulf Coast WDA",
    }
    assert (rows[1]["effective_date"], rows[1]["processed_date"], rows[1]["region"]) == (
        None,
        None,
        None,
    )


def test_texas_reports_an_unrecognised_field(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    records = [{**TEXAS[0], "naics_code": "62"}]
    with caplog.at_level("WARNING", logger="warnbot.sources.tx"):
        sources.get("TX").load(None, write_texas(tmp_path, records))
    assert "naics_code" in caplog.text


def test_texas_refuses_something_that_is_not_a_record_list(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="Expected a list"):
        sources.get("TX").load(None, write_texas(tmp_path, {"error": True}))


def test_no_state_is_posted_notice_by_notice() -> None:
    assert [s.state for s in sources.SOURCES.values() if s.posts] == []


def test_the_schedule_runs_every_state() -> None:
    workflow = Path(__file__).parent.parent / ".github" / "workflows" / "scheduled.yml"
    [states] = re.findall(r"^ +STATES: ([A-Z ]+)$", workflow.read_text(encoding="utf-8"), re.M)
    # California has a step of its own.
    assert sorted(states.split()) == sorted(set(sources.SOURCES) - {"CA"})
