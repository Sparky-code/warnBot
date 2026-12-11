from __future__ import annotations

import pytest

from warnbot import company
from warnbot.company import clean_name, company_key, group


@pytest.mark.parametrize(
    ("filed", "key"),
    [
        ("PAcific Gas and Electric Company - Rocklin", "pacific gas and electric"),
        ("Pacific Gas and Electric Company", "pacific gas and electric"),
        ("Constellis, LLC (1060 N Eastern Ave.)", "constellis"),
        ("Archer Aviation Inc. (Remote)", "archer aviation"),
        ("TJX Companies, Inc. dba T.J. Maxx", "tjx companies"),
        ("UPDATE 2 Republic National Distributing Company", "republic national distributing"),
        ("Catholic Guardian Services (Rescission)", "catholic guardian services"),
        ("Dan Schantz Farm & Greenhouses, LLC (UPDATED)", "dan schantz farm & greenhouses"),
        ("The Catalight Foundation", "catalight foundation"),
        ("Rite Aid #4821", "rite aid"),
        ("Dreyer’s Grand Ice Cream, Inc.", "dreyers grand ice cream"),
        ("Cinemark @ Alliance Towne Center", "cinemark"),
        ("24Hr Homecare, LLC", "24hr homecare"),
    ],
)
def test_names_one_employer_files_under_share_a_key(filed: str, key: str) -> None:
    assert company_key(filed) == key


def test_a_name_the_rules_cannot_simplify_keeps_itself() -> None:
    # never empty, never dropped
    assert company_key("LLC") == "llc"
    assert company_key("(Remote)") == "remote"
    assert company_key("#1") == "1"
    assert company_key("!!!") == "!!!"
    assert clean_name("(Remote)") == "(Remote)"


def test_a_known_link_can_be_named(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(company.ALIASES, "waymo", "alphabet")
    assert company_key("Waymo LLC") == "alphabet"
    assert company_key("Fitbit LLC") == "fitbit"  # no link named, so it stays itself


def row(name: str, **more: object) -> dict[str, object]:
    base: dict[str, object] = {
        "state": "CA",
        "company": name,
        "notice_date": "2026-11-03",
        "employees": 10,
        "notice_key": name,
        "address": name,
    }
    return {**base, **more}


def test_one_employers_notices_become_one_group() -> None:
    rows = [
        row("Pacific Gas and Electric Company - Rocklin", employees=4),
        row("Pacific Gas and Electric Company - Antioch", employees=6, notice_date="2026-11-05"),
        row("Pacific Gas and Electric Company Allison Parkway Vacaville", employees=1),
        row("Pacific Gas and Electric Company", employees=2, state="TX"),
        row("Acme Corp", employees=50),
    ]
    acme, pge, pge_texas = group(rows)
    assert (acme.name, acme.employees, acme.notices) == ("Acme Corp", 50, 1)
    assert pge.name == "Pacific Gas and Electric Company"
    assert (pge.state, pge.employees, pge.notices, pge.sites) == ("CA", 11, 3, 3)
    assert (pge.first_notice, pge.last_notice) == ("2026-11-03", "2026-11-05")
    assert len(pge.names) == 3  # every name as filed is kept
    # grouping stays within a state; each group notes where else the company filed
    assert (pge_texas.state, pge_texas.employees) == ("TX", 2)
    assert (pge.other_states, pge_texas.other_states, acme.other_states) == (["TX"], ["CA"], [])


def test_a_short_name_does_not_swallow_its_neighbours() -> None:
    kaiser, john_muir_health, john_muir_network = sorted(
        group(
            [
                row("Kaiser"),
                row("Kaiser Aluminum"),
                row("John Muir Health"),
                row("John Muir Physician Network"),
            ]
        ),
        key=lambda g: g.key,
    )[:3]
    assert john_muir_health.key != john_muir_network.key
    assert {g.key for g in group([row("Kaiser"), row("Kaiser Aluminum")])} == {
        "kaiser",
        "kaiser aluminum",
    }
    assert kaiser.key  # each stays its own group


def test_an_amended_site_is_counted_once_at_its_latest_figure() -> None:
    site = {"notice_key": "k", "address": "1 Main St", "effective_date": "2027-01-01"}
    rows = [
        row("Acme", employees=40, processed_date="2026-11-03", **site),
        row("Acme", employees=55, processed_date="2026-11-20", **site),
        row("Acme", employees=5, processed_date="2026-11-03", **{**site, "address": "2 Side St"}),
    ]
    [acme] = group(rows)
    assert (acme.employees, acme.sites, acme.notices) == (60, 2, 1)


def test_staged_dates_at_one_site_all_count() -> None:
    site = {"notice_key": "k", "address": "1 Main St"}
    rows = [
        row("Acme", employees=3, effective_date="2027-01-01", **site),
        row("Acme", employees=4, effective_date="2027-03-01", **site),
    ]
    [acme] = group(rows)
    assert (acme.employees, acme.effective_from, acme.effective_to) == (
        7,
        "2027-01-01",
        "2027-03-01",
    )


def test_unknown_counts_stay_unknown() -> None:
    [acme] = group([row("Acme", employees=None)])
    assert acme.employees is None
