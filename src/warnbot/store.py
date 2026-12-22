"""Notice state in SQLite: which WARN rows have been seen and which notices posted.

Replaces the Google Sheet the bot used to read and write, so no Google
credentials are needed.

A *row* is one line of a state's report (California's EDD report was the
first; `state` says which). A *notice* is one filing, which can
span several rows (one company filed 17 rows with different effective dates
for a single notice); rows are grouped into notices by company, address and
notice date, and the bot posts once per notice.

What identifies a filing differs by state, so a source may say it itself
with `notice_ref`, and rows with the same one are one notice: Georgia issues
a WARN ID; New York and Florida list one row per worksite, so the filing is
the company and the date; Pennsylvania gives only the month, and retitles an
amended notice.

Rows are never deleted, even when a later report no longer has them: the
state, not the report, is the record of what was published and posted (see
sources/ca.py for the EDD taking rows back out).

Notice status:
  seeded   already in the report on the first run; never posted
  pending  new; waiting to be posted
  posted   posted to Mastodon
  failed   posting failed MAX_ATTEMPTS times; left alone
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import sqlite3
from collections.abc import Iterable
from typing import Any

from warnbot.company import amends

MAX_ATTEMPTS = 5

ROW_FIELDS = (
    "county",
    "notice_date",
    "processed_date",
    "effective_date",
    "company",
    "layoff_closure",
    "employees",
    "address",
    "industry",
)


def _now() -> str:
    return dt.datetime.now(dt.UTC).isoformat(timespec="seconds")


def _norm(value: Any) -> str:
    return " ".join(str(value or "").lower().split())


def _sha(*parts: Any) -> str:
    return hashlib.sha256("\x1f".join(_norm(p) for p in parts).encode()).hexdigest()


# Stored like ROW_FIELDS, but part of a row's key only outside California (see _scope).
EXTRA_FIELDS = ("city", "region")

# Stored too, and part of a row's key only where a source sets them, so that
# keys issued before they existed stay as they are.
OPTIONAL_FIELDS = ("notice_ref", "date_precision")

DEFAULT_STATE = "CA"


def _state(row: dict[str, Any]) -> str:
    return str(row.get("state") or DEFAULT_STATE).upper()


def _scope(row: dict[str, Any]) -> tuple[str, ...]:
    """What sets one state's keys apart from another's.

    California's keys carry no state: they were issued before other states
    existed, and changing them would make every posted notice look new.
    """
    state = _state(row)
    return () if state == DEFAULT_STATE else (state,)


def row_key(row: dict[str, Any]) -> str:
    scope = _scope(row)
    extra = (row.get(f) for f in EXTRA_FIELDS) if scope else ()
    optional = (f"{f}={row[f]}" for f in OPTIONAL_FIELDS if row.get(f))
    return _sha(*scope, *(row.get(f) for f in ROW_FIELDS), *extra, *optional)


def notice_key(row: dict[str, Any]) -> str:
    if row.get("notice_ref"):
        return _sha(_state(row), "notice_ref", row["notice_ref"])
    return _sha(*_scope(row), row.get("company"), row.get("address"), row.get("notice_date"))


class Store:
    """Notice state on a connection from db.connect (the schema is migration 2 there)."""

    def __init__(self, conn: sqlite3.Connection):
        self.db = conn
        self.gone: list[str] = []  # companies of rows the last `record` found no longer listed
        self.db.row_factory = sqlite3.Row

    def is_empty(self, state: str = DEFAULT_STATE) -> bool:
        """True until the first rows of `state` are recorded (states are seeded one by one)."""
        found = self.db.execute("SELECT 1 FROM rows WHERE state = ? LIMIT 1", (state.upper(),))
        return found.fetchone() is None

    def record(self, rows: Iterable[dict[str, Any]], seed: bool) -> list[str]:
        """Store rows not seen before. Returns the keys of notices seen for the first time.

        New notices are 'seeded' when `seed` is true, otherwise 'pending'. A new
        row for a notice already known (pending, posted, ...) is stored but does
        not change the notice's status, so a posted notice is never reposted.
        """
        now = _now()
        status = "seeded" if seed else "pending"
        new_notices: list[str] = []
        listed: dict[str, set[str]] = {}
        with self.db:
            for row in rows:
                nk, state = notice_key(row), _state(row)
                fields = (*ROW_FIELDS, *EXTRA_FIELDS, *OPTIONAL_FIELDS)
                self.db.execute(
                    "INSERT OR IGNORE INTO rows"
                    f" (row_key, notice_key, state, {', '.join(fields)}, first_seen)"
                    f" VALUES (?, ?, ?, {', '.join('?' for _ in fields)}, ?)",
                    (row_key(row), nk, state, *(row.get(f) for f in fields), now),
                )
                cur = self.db.execute(
                    "INSERT OR IGNORE INTO notices (notice_key, state, status, first_seen)"
                    " VALUES (?, ?, ?, ?)",
                    (nk, state, status, now),
                )
                if cur.rowcount:
                    new_notices.append(nk)
                listed.setdefault(nk, set()).add(row_key(row))
            self.gone = self._mark_gone(listed, now)
        return new_notices

    def _mark_gone(self, listed: dict[str, set[str]], now: str) -> list[str]:
        """Mark the rows of each notice listed that the agency no longer lists.

        A notice corrected in place comes back with other rows (a new count, a
        new date, its stages written out afresh); the rows it no longer has are
        its earlier version. Only notices in this run are touched: one that is
        not listed at all (out of the window read, or dropped by the agency for
        a while) keeps what it had. A row listed again is current again.
        Returns the company of each row that went.
        """
        gone: list[str] = []
        for nk, keys in listed.items():
            marks = ", ".join("?" for _ in keys)
            went = self.db.execute(
                f"UPDATE rows SET gone = ? WHERE notice_key = ? AND gone IS NULL"
                f" AND row_key NOT IN ({marks}) RETURNING company",
                (now, nk, *keys),
            )
            gone += [str(r["company"]) for r in went]
            self.db.execute(
                f"UPDATE rows SET gone = NULL WHERE notice_key = ? AND gone IS NOT NULL"
                f" AND row_key IN ({marks})",
                (nk, *keys),
            )
        return gone

    def known(self, state: str) -> set[str]:
        """The notice keys already recorded for `state`."""
        rows = self.db.execute("SELECT notice_key FROM notices WHERE state = ?", (state.upper(),))
        return {row["notice_key"] for row in rows}

    def details(self, state: str) -> dict[str, dict[str, Any]]:
        """Notice key -> the fields its own page added, for `state`."""
        rows = self.db.execute(
            "SELECT notice_key, fields FROM details WHERE state = ?", (state.upper(),)
        )
        return {row["notice_key"]: json.loads(row["fields"]) for row in rows}

    def save_details(self, key: str, state: str, fields: dict[str, Any]) -> None:
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO details (notice_key, state, fields, fetched_at)"
                " VALUES (?, ?, ?, ?)",
                (key, state.upper(), json.dumps(fields, sort_keys=True), _now()),
            )

    def pending(self, limit: int, state: str = DEFAULT_STATE) -> list[dict[str, Any]]:
        """One state's notices waiting to be posted, oldest notice date first, rows aggregated."""
        keys = [
            r["notice_key"]
            for r in self.db.execute(
                """SELECT n.notice_key FROM notices n JOIN rows r USING (notice_key)
                   WHERE n.status = 'pending' AND n.state = ?
                   GROUP BY n.notice_key ORDER BY MIN(r.notice_date), MIN(r.first_seen) LIMIT ?""",
                (state.upper(), limit),
            )
        ]
        return [self.notice(k) for k in keys]

    def notice(self, key: str) -> dict[str, Any]:
        rows = [
            dict(r)
            for r in self.db.execute(
                "SELECT * FROM rows WHERE notice_key = ? AND gone IS NULL ORDER BY effective_date",
                (key,),
            )
        ]
        if not rows:
            raise KeyError(key)
        first = rows[0]
        effective = sorted({r["effective_date"] for r in rows if r["effective_date"]})
        known = [r["employees"] for r in rows if r["employees"] is not None]
        return {
            "notice_key": key,
            "state": first["state"],
            "company": first["company"],
            "address": first["address"],
            "city": first["city"],
            "date_precision": first["date_precision"],
            "county": first["county"],
            "notice_date": first["notice_date"],
            "layoff_closure": first["layoff_closure"],
            "industry": first["industry"],
            "employees": sum(known) if known else None,
            "effective_from": effective[0] if effective else None,
            "effective_to": effective[-1] if effective else None,
            "rows": len(rows),
        }

    def new_rows(self, start: str, end: str, by: str = "seen") -> list[dict[str, Any]]:
        """Rows that are new in [start, end), for every state.

        by="seen": first recorded in the period, leaving out what each state
        already listed on its first run (that is its history, not news). A
        new row of a notice first recorded before the period counts only if
        it amends the notice (`company.amends`): any other change an agency
        makes to an old record (a corrected address, a date the page prints
        afresh each day) is not news, and counting it put old notices back
        in the weekly post.
        by="notice": notice date in the period, for looking back over history.
        """
        if by == "notice":
            where = "r.notice_date >= ? AND r.notice_date < ?"
        elif by == "seen":
            where = (
                "r.first_seen >= ? AND r.first_seen < ? AND r.first_seen >"
                " (SELECT MIN(s.first_seen) FROM rows s WHERE s.state = r.state)"
            )
        else:
            raise ValueError(f"by must be 'seen' or 'notice', not {by!r}")
        found = self.db.execute(
            "SELECT r.*, n.first_seen AS notice_seen FROM rows r"
            f" JOIN notices n ON n.notice_key = r.notice_key WHERE r.gone IS NULL AND {where}",
            (start, end),
        )
        rows = []
        for record in found:
            row = dict(record)
            seen = row.pop("notice_seen")
            if by == "notice" or seen >= start or amends(row):
                rows.append(row)
        return rows

    def recent_rows(self, since: str) -> list[dict[str, Any]]:
        """Rows listed on or after `since`, each with the `listed` day it belongs to.

        A row recorded after its state's first run is listed the day it was
        first seen. A row from that first run is history: it is listed under
        the day the agency processed it, or failing that its notice date. A
        later row of an older notice that does not amend it (a corrected
        record) is listed where its notice was, as `new_rows` leaves it out
        of a week's news.
        """
        found = self.db.execute(
            """SELECT r.*, n.first_seen AS notice_seen,
                 (SELECT MIN(s.first_seen) FROM rows s WHERE s.state = r.state) AS state_seen
               FROM rows r JOIN notices n ON n.notice_key = r.notice_key
               WHERE r.gone IS NULL"""
        )
        rows = []
        for record in found:
            row = dict(record)
            notice_seen, state_seen = row.pop("notice_seen"), row.pop("state_seen")
            history = row.get("processed_date") or row.get("notice_date") or ""
            if row["first_seen"] <= state_seen:
                listed = history  # the state's first run
            elif notice_seen[:10] < row["first_seen"][:10] and not amends(row):
                listed = history if notice_seen <= state_seen else notice_seen[:10]
            else:
                listed = row["first_seen"][:10]
            if listed >= since:
                rows.append({**row, "listed": listed})
        return sorted(rows, key=lambda r: r["listed"], reverse=True)

    def status(self, key: str) -> dict[str, Any]:
        r = self.db.execute("SELECT * FROM notices WHERE notice_key = ?", (key,)).fetchone()
        if r is None:
            raise KeyError(key)
        return dict(r)

    def mark_posted(self, key: str, status_id: str | None) -> None:
        with self.db:
            self.db.execute(
                "UPDATE notices SET status = 'posted', status_id = ?, posted_at = ?,"
                " last_error = NULL WHERE notice_key = ?",
                (status_id, _now(), key),
            )

    def mark_failed(self, key: str, error: str) -> None:
        """Count a failed attempt; give up (status 'failed') after MAX_ATTEMPTS."""
        with self.db:
            self.db.execute(
                """UPDATE notices SET attempts = attempts + 1, last_error = ?,
                   status = CASE WHEN attempts + 1 >= ? THEN 'failed' ELSE status END
                   WHERE notice_key = ?""",
                (error[:500], MAX_ATTEMPTS, key),
            )

    def counts(self) -> dict[str, int]:
        return {
            r["status"]: r["n"]
            for r in self.db.execute("SELECT status, COUNT(*) AS n FROM notices GROUP BY status")
        }
