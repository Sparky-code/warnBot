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
        ("*RESCINDED* Hendall Inc.", "hendall"),
        ("JELD-WEN-rescinded", "jeld wen"),
        ("Pyrotechnique by Grucci, Inc. *notice rescinded", "pyrotechnique by grucci"),
        ("AeroFarms, Inc. - Rescinded", "aerofarms"),
        ("Hunter Douglas Fabrication Company Updated", "hunter douglas fabrication"),
        ("Zachry Industrial, Inc. (Baytown) Updated", "zachry industrial"),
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


def test_an_update_that_moves_the_date_replaces_the_original() -> None:
    # Massachusetts and Wisconsin list an update under the notice it updates,
    # restating its total; a new layoff date must not make it a second site.
    rows = [
        row(
            "Charles River", employees=68, effective_date="2026-03-01", processed_date="2026-01-05"
        ),
        row(
            "Charles River",
            employees=71,
            effective_date="2026-04-01",
            processed_date="2026-02-01",
            layoff_closure="Update 1: Change to Layoff Schedule",
        ),
    ]
    [g] = group(rows)
    assert (g.employees, g.sites, g.effective_from) == (71, 1, "2026-04-01")


def test_an_amendment_filed_as_its_own_notice_replaces_the_original() -> None:
    # Iowa and DC list an amendment as a notice of its own at the same place.
    rows = [
        row("CNH", notice_key="a", employees=52, notice_date="2026-01-06", city="Burlington"),
        row(
            "CNH",
            notice_key="b",
            employees=40,
            notice_date="2026-02-10",
            city="Burlington",
            layoff_closure="Amendment - Change in Number",
        ),
    ]
    [g] = group(rows)
    assert (g.employees, g.notices, g.sites) == (40, 2, 1)


def test_an_amendment_without_a_count_keeps_the_originals() -> None:
    rows = [
        row("Deere", notice_key="a", employees=90, effective_date="2026-03-01", city="Waterloo"),
        row(
            "Deere",
            notice_key="b",
            employees=0,  # Iowa's change of date carries 0 workers
            notice_date="2026-12-01",
            effective_date="2026-05-01",
            city="Waterloo",
            layoff_closure="Amendment - Change in Date",
        ),
    ]
    [g] = group(rows)
    assert (g.employees, g.effective_from) == (90, "2026-05-01")


def test_an_amendment_adding_workers_adds_to_the_count() -> None:
    rows = [
        row("Wells Fargo", notice_key="a", employees=49, city="Des Moines"),
        row(
            "Wells Fargo",
            notice_key="b",
            employees=7,
            notice_date="2026-12-01",
            city="Des Moines",
            layoff_closure="Amendment - Additional Employees",
        ),
    ]
    [g] = group(rows)
    assert g.employees == 56


def test_an_amendment_elsewhere_is_a_site_of_its_own() -> None:
    rows = [
        row("Acme", notice_key="a", employees=20, city="Ames", address=""),
        row(
            "Acme",
            notice_key="b",
            employees=5,
            city="Ottumwa",
            address="",
            layoff_closure="Updated",
        ),
    ]
    assert group(rows)[0].employees == 25


def test_an_undated_row_of_a_dated_layoff_is_the_same_layoff() -> None:
    # Virginia's page drops a notice's impact date on that very day.
    dated = row("Haynes", employees=83, effective_date="2027-01-05", processed_date="2026-12-01")
    undated = {**dated, "effective_date": None, "processed_date": "2027-01-05"}
    for rows in ([dated, undated], [undated, dated]):
        [g] = group(rows)
        assert (g.employees, g.sites, g.effective_from) == (83, 1, "2027-01-05")


@pytest.mark.parametrize(
    "marked",
    [
        {"company": "UPDATE Republic National Distributing"},  # Ohio
        {"company": "UPDATE 2 Republic National Distributing"},
        {"company": "Republic National Distributing (UPDATED)"},  # Pennsylvania
        {"company": "Republic National Distributing (Cleveland) Updated"},  # Texas
        {"company": "Republic National Distributing (Updated March 2026)"},
        {"company": "Republic National Distributing (updated from previous)"},  # Rhode Island
        {"address": "**UPDATED TO REVISE AFFECTED TOTAL**, 1 Main St"},  # Pennsylvania
    ],
)
def test_an_update_marked_in_the_name_replaces_the_original(marked: dict[str, str]) -> None:
    original = row("Republic National Distributing", notice_key="a", employees=200, city="Ohio")
    update = {
        **row("Republic National Distributing", notice_key="b", employees=150, city="Ohio"),
        "notice_date": "2026-12-01",
        "address": original["address"],
        **marked,
    }
    if "address" in marked:
        original["address"] = update["address"]
    [g] = group([original, update])
    assert (g.employees, g.sites) == (150, 1)


def test_a_name_that_merely_contains_the_word_is_no_update() -> None:
    assert not company.amends({"company": "UpdateLogic Inc", "layoff_closure": "Closure"})
    assert not company.amends({"company": "Revisions Salon", "layoff_closure": "Layoff"})


@pytest.mark.parametrize(
    "rescinded",
    [
        {"company": "AeroFarms, Inc. - Rescinded"},  # Virginia, the record retitled
        {"company": "AeroFarms, Inc. (Rescission)"},  # New York
        {"company": "*RESCINDED* AeroFarms, Inc."},  # Maryland
        {"layoff_closure": "Plant Closure (rescinded)"},  # Maryland's type
    ],
)
def test_a_rescinded_notice_counts_for_nothing(rescinded: dict[str, str]) -> None:
    notice = row("AeroFarms, Inc.", notice_key="a", employees=103, city="Danville")
    other = row("AeroFarms, Inc.", notice_key="c", employees=9, city="Abingdon")
    retitled = {**notice, **rescinded}
    [g] = group([notice, retitled, other])
    assert (g.employees, g.sites, g.name) == (9, 1, "AeroFarms, Inc.")
    # a rescission filed as a notice of its own takes out the notice at its place that day
    own = {**retitled, "notice_key": "b"}
    assert group([notice, own, other])[0].employees == 9
    # one whose original is not among the rows given is no layoff either
    assert group([retitled]) == []


def test_a_rescission_takes_out_the_latest_notice_at_its_place() -> None:
    older = row("Acme", notice_key="a", employees=40, city="Ames", notice_date="2026-01-05")
    later = row("Acme", notice_key="b", employees=30, city="Ames", notice_date="2026-06-01")
    rescission = row(
        "Acme (Rescission)", notice_key="c", employees=0, city="Ames", notice_date="2026-07-01"
    )
    rescission["address"] = older["address"] = later["address"] = "1 Main St"
    [g] = group([older, later, rescission])
    assert g.employees == 40


def test_a_later_filing_listed_beside_its_notice_restates_it() -> None:
    # New York: the same business, site and notice date, a later posting date
    site = {"notice_key": "k", "address": "1 Main St"}
    rows = [
        row("KORE", employees=51, effective_date="2025-07-28", processed_date="2025-08-18", **site),
        row("KORE", employees=40, effective_date="2025-09-01", processed_date="2026-03-24", **site),
    ]
    [g] = group(rows)
    assert (g.employees, g.sites, g.effective_from) == (40, 1, "2025-09-01")
