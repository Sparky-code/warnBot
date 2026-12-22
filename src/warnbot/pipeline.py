"""One run of the pipeline: record one state's new WARN Act notices.

No state is posted notice by notice any more (see sources/); step 3 only
applies to a source that sets `posts`.

Each run, for one state (California unless told otherwise):
  1. loads the state's current WARN report through its source (sources/),
     as rows,
  2. records rows not seen before in SQLite (a state's very first run only
     seeds: everything already in the report is marked as seen, nothing is
     posted),
  3. posts up to `max_posts` pending notices, one post per notice, oldest first.

The CLI (`warnbot run`) wraps this in the job runner, which holds the run
lock, records the run and alerts on failure.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any

from warnbot import sources
from warnbot.format import format_notice
from warnbot.store import DEFAULT_STATE, Store
from warnbot.store import notice_key as store_notice_key

Poster = Callable[[str, str], dict[str, Any]]


def _default_poster(text: str, key: str) -> dict[str, Any]:
    from warnbot.mastodon import post_status

    return post_status(text, idempotency_key=key)


class PostsFailedError(RuntimeError):
    """Some posts failed. They are retried on later runs; raised so the run alerts."""


def run(
    conn: sqlite3.Connection,
    *,
    max_posts: int = 20,
    dry_run: bool = False,
    report_url: str | None = None,
    report_file: str | Path | None = None,
    state: str = DEFAULT_STATE,
    poster: Poster = _default_poster,
    log: Callable[[str], None] = print,
) -> dict[str, Any]:
    """Run the pipeline against `conn`. Returns counts for logging and tests.

    A dry run works on an in-memory copy of the database, so it changes no
    notice state. Raises PostsFailedError after the run if any post failed.
    """
    source = sources.get(state)
    rows, origin = source.load(report_url, report_file)
    log(f"Parsed {len(rows)} {source.state} rows from {origin}")

    if dry_run:
        copy = sqlite3.connect(":memory:", autocommit=False)
        conn.backup(copy)
        store = Store(copy)
    else:
        store = Store(conn)
    try:
        first = store.is_empty(source.state)
        if source.details and (source.details_first or not first):
            # A first run fetches every page (details_first): one held back
            # would be recorded later as new.
            rows = _with_details(
                store, source, rows, log, cap=None if first else source.details_cap
            )
        seed = first or not source.posts
        new = store.record(rows, seed=seed)
        if store.gone:
            names = "; ".join(sorted(set(store.gone)))
            log(f"{len(store.gone)} rows of corrected notices are no longer listed: {names}")
        if first:
            log(f"First run: seeded {len(new)} existing notices without posting")
        elif not source.posts:
            log(f"{len(new)} new notices recorded; {source.state} is not posted")
        else:
            log(f"{len(new)} new notices")

        posted = 0
        errors: list[str] = []
        for notice in store.pending(max_posts, source.state):
            text = format_notice(notice)
            if dry_run:
                log(f"--- would post ({notice['rows']} row(s)) ---\n{text}\n")
                continue
            try:
                result = poster(text, notice["notice_key"])
                status_id = str(result.get("id")) if result else None
                store.mark_posted(notice["notice_key"], status_id)
                posted += 1
            except Exception as exc:  # keep going; the notice is retried next run
                log(f"Posting {notice['company']} failed: {exc}")
                store.mark_failed(notice["notice_key"], str(exc))
                errors.append(str(exc))
        counts = store.counts()
    finally:
        if dry_run:
            store.db.close()

    summary = {
        "state": source.state,
        "rows": len(rows),
        "new": len(new),
        "seeded": first,
        "posts": source.posts,
        "posted": posted,
        "failed": len(errors),
        "status": counts,
    }
    log(f"Posted {posted}, failed {len(errors)}; notices by status: {counts}")
    if errors:
        raise PostsFailedError(f"{len(errors)} post(s) failed, last: {errors[-1]}")
    return summary


def _with_details(
    store: Store,
    source: sources.Source,
    rows: list[dict[str, Any]],
    log: Callable[[str], None],
    cap: int | None = None,
) -> list[dict[str, Any]]:
    """The rows, with what each notice's own page adds, for a source that has pages.

    A notice's page is fetched once, the first time the notice is seen, and
    what it gave is kept (`details`) and applied to the notice's rows on every
    run after, so the rows keep their row keys. Notices recorded before (on
    the state's first run, unless the source sets `details_first`, or before
    this was added) are left as they were: filling them in now would record
    them again as new rows. At most `cap` pages are fetched a run (None: no
    limit); a notice still waiting for its page is held back to the next run
    rather than recorded without it. A page that cannot be fetched lets the
    notice be recorded without it.
    """
    assert source.details is not None
    known = store.known(source.state)
    kept = store.details(source.state)
    waiting: set[str] = set()
    fetched = 0
    for row in rows:
        key = store_notice_key(row)
        if key in known or key in kept or key in waiting or not row.get("notice_ref"):
            continue
        if cap is not None and fetched >= cap:
            waiting.add(key)
            continue
        fetched += 1
        try:
            fields = source.details(str(row["notice_ref"]))
        except Exception as exc:  # recorded without it; the run goes on
            log(f"No details for {row['company']} ({row['notice_ref']}): {exc}")
            fields = {}
        store.save_details(key, source.state, fields)
        kept[key] = fields
    if fetched:
        log(f"Fetched {fetched} notice page(s)")
    if waiting:
        log(f"{len(waiting)} new notice(s) wait for their pages until the next run")
    out: list[dict[str, Any]] = []
    for row in rows:
        key = store_notice_key(row)
        if key in waiting:
            continue
        for name, value in kept.get(key, {}).items():
            if value not in (None, "") and row.get(name) in (None, ""):
                row = {**row, name: value}
        out.append(row)
    return out


def describe(summary: dict[str, Any]) -> str:
    """One line for the run record."""
    # California's lines keep their original wording; other states are named.
    prefix = "" if summary["state"] == DEFAULT_STATE else f"{summary['state']}: "
    if summary["seeded"]:
        return f"{prefix}seeded {summary['new']} notices from {summary['rows']} rows"
    if not summary["posts"]:
        return f"{prefix}{summary['rows']} rows, {summary['new']} new notices, not posted"
    return (
        f"{prefix}{summary['rows']} rows, {summary['new']} new notices, {summary['posted']} posted"
    )
