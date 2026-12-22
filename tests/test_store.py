from __future__ import annotations

from typing import Any

import pytest

from tests.conftest import make_report, row
from warnbot import db, store
from warnbot.parse import parse_report
from warnbot.store import MAX_ATTEMPTS, Store


def parsed(rows: list[list[Any]]) -> list[dict[str, Any]]:
    return parse_report(make_report(rows))


def test_first_run_seeds_and_posts_nothing(report_rows: list[list[Any]]) -> None:
    store = Store(db.connect(":memory:"))
    assert store.is_empty()
    new = store.record(parsed(report_rows), seed=True)
    assert len(new) == 3  # Acme, USRA (three rows, one notice), David's Bridal
    assert store.pending(20) == []
    assert store.counts() == {"seeded": 3}


def test_later_new_notice_becomes_pending_and_groups_rows(report_rows: list[list[Any]]) -> None:
    store = Store(db.connect(":memory:"))
    store.record(parsed(report_rows[:1]), seed=True)
    new = store.record(parsed(report_rows), seed=False)  # same report, more rows
    assert len(new) == 2
    pending = store.pending(20)
    assert [n["company"] for n in pending] == [
        "USRA at ARC",
        "David’s Bridal, LLC",
    ]  # oldest notice first
    usra = pending[0]
    assert usra["rows"] == 3
    assert usra["employees"] == 7
    assert (usra["effective_from"], usra["effective_to"]) == ("2026-12-31", "2027-03-31")


def test_rerecording_the_same_rows_is_a_no_op(report_rows: list[list[Any]]) -> None:
    store = Store(db.connect(":memory:"))
    store.record(parsed(report_rows), seed=True)
    assert store.record(parsed(report_rows), seed=False) == []
    assert store.pending(20) == []


def test_late_row_for_a_posted_notice_is_stored_but_not_reposted(
    report_rows: list[list[Any]],
) -> None:
    store = Store(db.connect(":memory:"))
    store.record(parsed(report_rows[:1]), seed=True)
    store.record(parsed(report_rows[1:3]), seed=False)
    [usra] = store.pending(20)
    store.mark_posted(usra["notice_key"], "123")
    store.record(parsed(report_rows[1:4]), seed=False)  # a third USRA row arrives later
    assert store.pending(20) == []
    assert store.notice(usra["notice_key"])["rows"] == 3
    assert store.status(usra["notice_key"])["status_id"] == "123"


def test_failed_posts_retry_then_give_up() -> None:
    store = Store(db.connect(":memory:"))
    store.record(parsed([row("Acme Corp", "2026-11-10", "2027-01-10", 120)]), seed=False)
    [notice] = store.pending(20)
    for attempt in range(1, MAX_ATTEMPTS):
        store.mark_failed(notice["notice_key"], "HTTP 503")
        assert len(store.pending(20)) == 1, f"still retried after attempt {attempt}"
    store.mark_failed(notice["notice_key"], "HTTP 503")
    assert store.pending(20) == []
    status = store.status(notice["notice_key"])
    assert (status["status"], status["attempts"], status["last_error"]) == (
        "failed",
        MAX_ATTEMPTS,
        "HTTP 503",
    )


def test_pending_respects_the_limit(report_rows: list[list[Any]]) -> None:
    store = Store(db.connect(":memory:"))
    store.record(parsed(report_rows), seed=False)
    assert len(store.pending(1)) == 1


def test_states_have_their_own_keys_and_are_seeded_one_by_one(
    report_rows: list[list[Any]],
) -> None:
    store = Store(db.connect(":memory:"))
    california = parsed(report_rows)
    store.record(california, seed=True)
    assert not store.is_empty("CA") and store.is_empty("NY")

    # The same filing reported by another state is a different notice.
    new_york = [{**r, "state": "NY"} for r in california]
    new = store.record(new_york, seed=store.is_empty("NY"))
    assert len(new) == 3
    assert store.counts() == {"seeded": 6}

    later = {**new_york[0], "company": "Later Corp", "state": "NY"}
    store.record([later], seed=False)
    assert store.pending(20) == []  # nothing pending for California
    [notice] = store.pending(20, "ny")
    assert (notice["company"], notice["state"]) == ("Later Corp", "NY")


# Published rows with the keys the live state holds for them (the state branch, 2026-12-17).
KEPT_KEYS = [
    (
        {"state": "CA", "county": "Riverside County", "notice_date": "2026-10-05",
         "processed_date": "2026-10-05", "effective_date": "2026-12-04",
         "company": "AMF Bowling Centers, Inc. Castle Park", "layoff_closure": "Layoff Permanent",
         "employees": 130, "address": "3500 Polk Street Riverside CA 92505",
         "industry": "71 Arts Entertainment and Recreation"},
        "0329d0db125769a75b89aceeafabd957c178160295a41ebc0696541c3e6267ab",
        "219eb7ccf4cc3dfc1876e2dbe2c5f6fa9bd5de8d204827100d81eebdf3de4dc5",
    ),
    (
        {"state": "TX", "county": "Dallas County", "notice_date": "2026-08-25",
         "processed_date": "2026-08-25", "effective_date": "2026-10-31",
         "company": "Birchstone Management,LLC", "layoff_closure": "", "employees": 55,
         "address": "", "industry": None, "city": "Dallas", "region": "Dallas County WDA"},
        "0022486b757c5e5c493b0ba4cf49a87d2fb05e6f7f8881ce5dd91e0d03dcf04b",
        "2ec281b42ae6913e991526daf28c802a1ed2d9c2026a706eb22b7c8b7989333f",
    ),
    (
        {"state": "NJ", "county": "", "notice_date": "2007-12-01", "processed_date": None,
         "effective_date": "2008-01-31", "company": "FLOORSERVE", "layoff_closure": "",
         "employees": 4, "address": "", "industry": None, "city": "STATEWIDE", "region": None,
         "notice_ref": "FLOORSERVE | 2007-12", "date_precision": "month"},
        "000b6fff29d39fc50a68a041f2f2c410218b8e5f803b8fabe992127e069ffddb",
        "fc3a5def95c615950d3831dbc01266376b012d1e60ee1dcf4006dfb166b926a4",
    ),
]  # fmt: skip


@pytest.mark.parametrize(("row", "row_key", "notice_key"), KEPT_KEYS, ids=["CA", "TX", "NJ"])
def test_keys_already_in_the_state_do_not_change(
    row: dict[str, Any], row_key: str, notice_key: str
) -> None:
    # A changed key would make every recorded notice look new. If this fails,
    # the state needs a migration; do not just update the keys here.
    assert (store.row_key(row), store.notice_key(row)) == (row_key, notice_key)


def test_a_row_without_a_state_is_californias(report_rows: list[list[Any]]) -> None:
    plain = parsed(report_rows)[0]
    assert store.notice_key(plain) == store.notice_key({**plain, "state": "CA"})
    assert store.row_key(plain) == store.row_key({**plain, "state": "ca"})
    assert store.notice_key(plain) != store.notice_key({**plain, "state": "NY"})


def test_outside_california_the_city_tells_rows_apart() -> None:
    store = Store(db.connect(":memory:"))
    base = {"state": "TX", "company": "Acme", "notice_date": "2026-12-01", "employees": 5}
    store.record([{**base, "city": "Austin"}, {**base, "city": "Waco"}], seed=False)
    [notice] = store.pending(20, "TX")  # one filing, two sites
    assert (notice["rows"], notice["employees"], notice["city"]) == (2, 10, "Austin")


def test_a_source_can_say_what_one_filing_is() -> None:
    store = Store(db.connect(":memory:"))
    site = {"state": "NY", "company": "Acme", "notice_date": "2026-12-01", "notice_ref": "Acme | 1"}
    rows = [
        {**site, "address": "1 Main St", "employees": 5},
        {**site, "address": "2 Side St", "employees": 7},
        {**site, "company": "Acme (Rescission)", "address": "1 Main St", "employees": 0},
        {**site, "address": "9 Other St", "employees": 1, "notice_ref": "Acme | 2"},
    ]
    assert len(store.record(rows, seed=False)) == 2
    notices = sorted((n["rows"], n["employees"]) for n in store.pending(20, "NY"))
    assert notices == [(1, 1), (3, 12)]


def test_optional_fields_leave_earlier_keys_alone() -> None:
    from warnbot.store import notice_key, row_key

    texas = {"state": "TX", "company": "Acme", "notice_date": "2026-12-01", "city": "Waco"}
    unset = {**texas, "notice_ref": None, "date_precision": None}
    assert (row_key(texas), notice_key(texas)) == (row_key(unset), notice_key(unset))
    assert row_key(texas) != row_key({**texas, "date_precision": "month"})


def test_date_precision_is_kept_with_the_notice() -> None:
    store = Store(db.connect(":memory:"))
    row = {"state": "PA", "company": "Acme", "notice_date": "2026-12-01", "date_precision": "month"}
    store.record([row], seed=False)
    [notice] = store.pending(20, "PA")
    assert notice["date_precision"] == "month"


def test_rows_a_corrected_notice_no_longer_lists_stop_counting() -> None:
    conn = db.connect(":memory:")
    store = Store(conn)
    notice = {
        "state": "IL",
        "company": "MAT Holdings",
        "notice_ref": "20260826001",
        "notice_date": "2026-08-25",
    }
    other = {
        "state": "IL",
        "company": "Acme",
        "notice_ref": "1",
        "employees": 5,
        "notice_date": "2026-08-01",
    }
    store.record([{**notice, "employees": 97}, other], seed=True)
    # the agency writes the notice out afresh as stages; Acme is not listed this time
    stages = [
        {**notice, "employees": n, "effective_date": d}
        for n, d in ((19, "2026-11-30"), (11, "2026-12-18"))
    ]
    store.record(stages, seed=False)
    current = sorted((r["company"], r["employees"]) for r in store.recent_rows("2000-01-01"))
    assert current == [("Acme", 5), ("MAT Holdings", 11), ("MAT Holdings", 19)]
    # a row listed again is current again
    store.record([{**notice, "employees": 97}], seed=False)
    current = sorted((r["company"], r["employees"]) for r in store.recent_rows("2000-01-01"))
    assert current == [("Acme", 5), ("MAT Holdings", 97)]
    gone = conn.execute("SELECT COUNT(*) FROM rows WHERE gone IS NOT NULL").fetchone()[0]
    assert (gone, store.gone) == (2, ["MAT Holdings", "MAT Holdings"])
