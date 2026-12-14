from __future__ import annotations

from pathlib import Path
from types import ModuleType

import pytest

from warnbot import sources, store
from warnbot.sources import de, ks, me, vt

# The JobLink WARN search of each state from 2025-01-01, as a GitHub runner
# fetched it on 2026-12-13, cut to the page's <main> element.
FIXTURES = Path(__file__).parent / "fixtures" / "joblink"

# state module -> (records on the page, records whose ZIP is the state's own)
EXPECTED = {ks: (23, 20), me: (14, 12), vt: (14, 14), de: (8, 2)}


@pytest.mark.parametrize("module", list(EXPECTED), ids=lambda m: m.STATE)
def test_each_states_search_page_is_read(module: ModuleType) -> None:
    rows, _ = module.load(None, FIXTURES / f"{module.STATE.lower()}.html")
    records, in_state = EXPECTED[module]
    assert len(rows) == records
    assert sum(1 for row in rows if row["city"]) == in_state
    assert {row["state"] for row in rows} == {module.STATE}
    assert all(row["notice_ref"].isdigit() for row in rows)  # the system's own record ID
    assert all(row["notice_date"] >= "2025-01-01" for row in rows)
    assert all(row["region"] and not row["region"][0].isdigit() for row in rows)
    assert set(rows[0]) == {"state", *store.ROW_FIELDS, *store.EXTRA_FIELDS, "notice_ref"}


def test_a_head_office_elsewhere_is_not_the_city() -> None:
    rows, _ = de.load(None, FIXTURES / "de.html")
    elsewhere = [row for row in rows if not row["city"]]
    assert elsewhere and all(
        "Fort Lauderdale" in row["address"] or row["address"] for row in elsewhere
    )


@pytest.mark.parametrize("module", list(EXPECTED), ids=lambda m: m.STATE)
def test_each_state_is_registered_on_its_own_site(module: ModuleType) -> None:
    source = sources.get(module.STATE)
    assert source.page == module.PAGE == f"{module.SITE.root}/search/warn_lookups/new"


@pytest.mark.live
@pytest.mark.parametrize("module", list(EXPECTED), ids=lambda m: m.STATE)
def test_live_search_answers(module: ModuleType) -> None:
    rows, _ = module.load()
    assert rows and all(row["state"] == module.STATE for row in rows)


def test_a_records_page_gives_its_number_of_workers() -> None:
    from warnbot.sources import joblink

    page = (FIXTURES / "ks-record.html").read_text(encoding="utf-8")
    assert joblink.parse_details(page) == {"employees": 73}
    assert joblink.parse_details(
        page.replace(
            "<p class='definition-list__definition'>73</p>",
            "<p class='definition-list__definition'>TBD</p>",
        )
    ) == {"employees": None}
    with pytest.raises(ValueError, match="company name"):
        joblink.parse_details("<html>Just a moment...</html>")


def test_each_job_site_state_has_its_records_pages_read() -> None:
    for module in EXPECTED:
        assert sources.get(module.STATE).details is module.details
