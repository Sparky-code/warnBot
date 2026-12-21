from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from xml.etree import ElementTree as ET

from warnbot import db, site
from warnbot.store import Store

ATOM = "{http://www.w3.org/2005/Atom}"
NOW = dt.datetime(2026, 12, 11, 6, 0, tzinfo=dt.UTC)


def rows() -> list[dict[str, object]]:
    base = {"notice_date": "2026-12-01", "effective_date": "2027-02-01", "address": "1 Main St"}
    return [
        {**base, "listed": "2026-12-04", "state": "CA", "company": "Acme Corp - Lodi",
         "employees": 40, "notice_key": "a"},
        {**base, "listed": "2026-12-04", "state": "CA", "company": "Acme Corp - Napa",
         "employees": 60, "notice_key": "b", "address": "2 Side St"},
        {**base, "listed": "2026-12-02", "state": "TX", "company": "Acme Corp",
         "employees": 5, "notice_key": "c"},
        {**base, "listed": "2026-12-02", "state": "PA", "company": "<b>Bold</b> & Sons",
         "employees": None, "notice_key": "d", "date_precision": "month"},
    ]  # fmt: skip


def test_the_feed_has_one_entry_per_company_per_state_per_day() -> None:
    root = ET.fromstring(site.feed(rows(), "https://example.org/w/", None, NOW))
    entries = root.findall(f"{ATOM}entry")
    titles = [e.findtext(f"{ATOM}title") for e in entries]
    assert titles[0] == "Acme Corp (CA): 100 employees"  # two filings, one entry
    assert "Acme Corp (TX): 5 employees" in titles
    assert len(entries) == 3
    first = entries[0]
    assert first.findtext(f"{ATOM}id") == "tag:warnbot,2026:CA/acme/2026-12-04"
    assert "Also filed in TX" in (first.findtext(f"{ATOM}summary") or "")
    assert "at 2 sites in CA" in (first.findtext(f"{ATOM}summary") or "")
    assert root.findtext(f"{ATOM}updated") == "2026-12-11T06:00:00Z"
    ids = [e.findtext(f"{ATOM}id") for e in entries]
    assert len(set(ids)) == len(ids)


def test_a_state_feed_holds_only_that_state() -> None:
    texas = [r for r in rows() if r["state"] == "TX"]
    root = ET.fromstring(site.feed(texas, "https://example.org/w/", "TX", NOW))
    assert root.findtext(f"{ATOM}id") == "https://example.org/w/states/TX.xml"
    assert [e.findtext(f"{ATOM}title") for e in root.findall(f"{ATOM}entry")] == [
        "Acme Corp (TX): 5 employees"
    ]


def test_filed_text_is_escaped_in_the_page() -> None:
    text = site.page(rows(), NOW)
    assert "<b>" not in text
    assert "&lt;b&gt;Bold&lt;/b&gt; &amp; Sons" in text
    assert 'id="d2026-12-04"' in text and "not stated" in text
    assert "Friday, 4 December 2026" in text
    assert "Dates for PA show the month only." in text
    assert 'id="week"' not in text  # no week given: the page starts with the days


def test_build_writes_every_file(tmp_path: Path) -> None:
    counts = site.build(rows(), tmp_path / "public", "https://example.org/w")
    assert counts == {"rows": 4, "states": 3, "days": 2}
    names = sorted(
        p.relative_to(tmp_path / "public").as_posix()
        for p in (tmp_path / "public").rglob("*")
        if p.is_file()
    )
    assert names == [
        "feed.xml", "index.html", "notices.csv", "notices.json",
        "states/CA.xml", "states/PA.xml", "states/TX.xml", "tokens.css",
    ]  # fmt: skip
    data = json.loads((tmp_path / "public" / "notices.json").read_text())
    assert data[0]["company"] == "Acme Corp - Lodi" and "notice_key" not in data[0]
    assert "https://example.org/w/feed.xml" in (tmp_path / "public" / "feed.xml").read_text()


def test_history_is_listed_by_its_own_dates_and_news_by_the_day_it_was_seen() -> None:
    conn = db.connect(":memory:")
    store = Store(conn)
    old = {
        "state": "TX",
        "company": "Old Co",
        "notice_date": "2026-11-20",
        "processed_date": "2026-11-21",
    }
    store.record([old], seed=True)
    conn.execute("UPDATE rows SET first_seen = '2026-12-01T00:00:00+00:00'")
    store.record([{**old, "company": "New Co"}], seed=True)
    conn.execute(
        "UPDATE rows SET first_seen = '2026-12-09T00:00:00+00:00' WHERE company = 'New Co'"
    )
    listed = {r["company"]: r["listed"] for r in store.recent_rows("2026-11-01")}
    assert listed == {"Old Co": "2026-11-21", "New Co": "2026-12-09"}
    assert [r["company"] for r in store.recent_rows("2026-12-01")] == ["New Co"]
    week = store.new_rows("2026-12-07", "2026-12-14")
    assert [r["company"] for r in week] == ["New Co"]  # the first run's rows are not news
    assert [r["company"] for r in store.new_rows("2026-11-16", "2026-11-23", by="notice")] == [
        "Old Co", "New Co",
    ]  # fmt: skip
    # A later row of the old notice is news only if it amends it.
    conn.execute(
        "UPDATE notices SET first_seen = '2026-12-01T00:00:00+00:00'"
        " WHERE notice_key IN (SELECT notice_key FROM rows WHERE company = 'Old Co')"
    )
    store.record([{**old, "processed_date": "2026-12-10"}], seed=True)
    store.record([{**old, "processed_date": "2026-12-11", "layoff_closure": "Updated"}], seed=True)
    conn.execute(
        "UPDATE rows SET first_seen = '2026-12-10T00:00:00+00:00'"
        " WHERE company = 'Old Co' AND processed_date >= '2026-12-10'"
    )
    week = store.new_rows("2026-12-07", "2026-12-14")
    assert sorted((r["company"], r.get("layoff_closure") or "") for r in week) == [
        ("New Co", ""),
        ("Old Co", "Updated"),
    ]


def _week(**overrides: object) -> site.Week:
    base: dict[str, object] = {
        "start": dt.date(2026, 11, 30),
        "end": dt.date(2026, 12, 7),
        "rows": rows(),
    }
    return site.Week(**{**base, **overrides})  # type: ignore[arg-type]


def test_the_week_leads_with_figures_the_largest_and_each_state() -> None:
    text = site.page(rows(), NOW, _week())
    assert text.index('id="week"') < text.index('id="days"')
    assert "Week of 30 November 2026" in text
    assert "Monday 30 November 2026 to Sunday 6 December 2026" in text
    week = text[text.index('id="week"') : text.index('id="days"')]
    # Acme's two California sites are one company; Bold gave no count
    assert '<p class="tile-value">105</p>' in week
    assert '<p class="tile-value">3</p>' in week  # companies: Acme CA, Acme TX, Bold PA
    assert "1 company gave no count" in week
    assert "CA, PA, TX" in week
    by_state = week[week.index("By state") :]
    assert (
        by_state.index("<td>CA</td>")
        < by_state.index("<td>TX</td>")
        < by_state.index("<td>PA</td>")
    )


def test_a_week_so_far_and_a_comparison() -> None:
    earlier = [{**rows()[0], "employees": 7}]
    text = site.page(rows(), NOW, _week(complete=False, end=dt.date(2026, 12, 3), previous=earlier))
    assert "This week so far" in text
    assert "Monday 30 November 2026 to Wednesday 2 December 2026" in text
    assert "7 the week before" in text
    assert "started reading" not in text


def test_states_that_joined_during_the_week_are_named() -> None:
    text = site.page(rows(), NOW, _week(joined=["IL", "NC"]))
    assert "warnBot started reading IL, NC during this week." in text


def test_an_empty_week_says_so() -> None:
    assert "No new notices this week." in site.page(rows(), NOW, _week(rows=[]))


def test_large_figures_are_compact() -> None:
    assert [site._compact(n) for n in (1284, 12_900, 10_000, 2_450_000)] == [
        "1,284", "12.9K", "10K", "2.5M",
    ]  # fmt: skip


def test_a_corrected_row_of_an_older_notice_is_listed_with_its_notice() -> None:
    conn = db.connect(":memory:")
    store = Store(conn)
    first = {"state": "VA", "company": "Seed", "notice_date": "2026-11-01"}
    store.record([first], seed=True)  # the state's first run
    conn.execute("UPDATE rows SET first_seen = '2026-12-01T00:00:00+00:00'")
    conn.execute("UPDATE notices SET first_seen = '2026-12-01T00:00:00+00:00'")
    haynes = {"state": "VA", "company": "Haynes", "notice_date": "2026-12-03"}
    store.record([haynes], seed=True)
    conn.execute(
        "UPDATE rows SET first_seen = '2026-12-05T00:00:00+00:00' WHERE company = 'Haynes'"
    )
    conn.execute(
        "UPDATE notices SET first_seen = '2026-12-05T00:00:00+00:00'"
        " WHERE notice_key IN (SELECT notice_key FROM rows WHERE company = 'Haynes')"
    )
    store.record([{**haynes, "effective_date": "2027-01-05"}], seed=True)  # a later correction
    conn.execute(
        "UPDATE rows SET first_seen = '2026-12-20T00:00:00+00:00'"
        " WHERE company = 'Haynes' AND effective_date IS NOT NULL"
    )
    listed = sorted((r["company"], r["listed"]) for r in store.recent_rows("2026-10-01"))
    assert listed == [
        ("Haynes", "2026-12-05"),
        ("Haynes", "2026-12-05"),  # with its notice, not on 2026-12-20
        ("Seed", "2026-11-01"),
    ]
