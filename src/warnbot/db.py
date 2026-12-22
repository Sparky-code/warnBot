"""SQLite state: one file, schema managed by a numbered migration list.

Each entry in MIGRATIONS runs once, in order; PRAGMA user_version records how
many have been applied. To change the schema, append a new entry; never edit
an old one.
"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

DEFAULT_PATH = Path("data/warnbot.db")

MIGRATIONS: list[str] = [
    # 1: job runs
    """
    CREATE TABLE runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        job TEXT NOT NULL,
        started_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
        finished_at TEXT,
        ok INTEGER,
        dry_run INTEGER NOT NULL DEFAULT 0,
        detail TEXT
    );
    """,
    # 2: report rows and the notices they group into (see store.py). IF NOT
    # EXISTS adopts a database made before migrations were numbered.
    """
    CREATE TABLE IF NOT EXISTS rows (
        row_key        TEXT PRIMARY KEY,
        notice_key     TEXT NOT NULL,
        county         TEXT,
        notice_date    TEXT NOT NULL,
        processed_date TEXT,
        effective_date TEXT,
        company        TEXT NOT NULL,
        layoff_closure TEXT,
        employees      INTEGER,
        address        TEXT,
        industry       TEXT,
        first_seen     TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS rows_notice ON rows (notice_key);
    CREATE TABLE IF NOT EXISTS notices (
        notice_key  TEXT PRIMARY KEY,
        status      TEXT NOT NULL CHECK (status IN ('seeded', 'pending', 'posted', 'failed')),
        first_seen  TEXT NOT NULL,
        status_id   TEXT,
        posted_at   TEXT,
        attempts    INTEGER NOT NULL DEFAULT 0,
        last_error  TEXT
    );
    """,
    # 3: one-off posts (such as the intro), so each is posted at most once
    """
    CREATE TABLE announcements (
        key       TEXT PRIMARY KEY,
        status_id TEXT NOT NULL,
        posted_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
    );
    """,
    # 4: which state a row and its notice come from (USPS code). Everything
    # recorded before this was California.
    """
    ALTER TABLE rows ADD COLUMN state TEXT NOT NULL DEFAULT 'CA';
    ALTER TABLE notices ADD COLUMN state TEXT NOT NULL DEFAULT 'CA';
    CREATE INDEX notices_state ON notices (state, status);
    """,
    # 5: what other states report and California's report does not: the city
    # as its own field, and the state's own region (Texas: the Workforce
    # Development Area)
    """
    ALTER TABLE rows ADD COLUMN city TEXT;
    ALTER TABLE rows ADD COLUMN region TEXT;
    """,
    # 6: what identifies a filing where a source can say (an agency's own
    # notice ID, or the source's idea of one filing), and how exact the
    # notice date is ('month' where a state publishes only the month; NULL
    # means the day is as published)
    """
    ALTER TABLE rows ADD COLUMN notice_ref TEXT;
    ALTER TABLE rows ADD COLUMN date_precision TEXT;
    """,
    # 7: what a notice's own page added to its rows (the number of workers,
    # where a state's list leaves it out), fetched once when the notice is
    # first seen and applied to its rows on every later run, so they keep
    # their row keys
    """
    CREATE TABLE details (
        notice_key TEXT PRIMARY KEY,
        state TEXT NOT NULL,
        fields TEXT NOT NULL,
        fetched_at TEXT NOT NULL
    );
    """,
    # 8: Virginia's page printed the day it was read as the impact date of
    # two notices that have none, so each run recorded them again (Haynes
    # Furniture, AeroFarms: a row a day from 2026-12-12). Drop those rows;
    # the source now reads such a date as none, and the next run records one
    # row for each without it.
    """
    DELETE FROM rows
    WHERE state = 'VA'
      AND effective_date = substr(first_seen, 1, 10)
      AND notice_key IN (
          SELECT notice_key FROM rows WHERE state = 'VA'
          GROUP BY notice_key HAVING COUNT(DISTINCT effective_date) > 2
      );
    """,
    # 9: when a row was last listed, kept only once it is not. An agency that
    # corrects a notice in place lists it with other rows; the ones it no
    # longer lists are an earlier version of the notice and stop counting.
    """
    ALTER TABLE rows ADD COLUMN gone TEXT;
    """,
]


def db_path() -> Path:
    return Path(os.environ.get("WARNBOT_DB", DEFAULT_PATH))


def connect(path: Path | str | None = None) -> sqlite3.Connection:
    """Open the database (creating it and its folder) and apply pending migrations."""
    target = Path(path) if path is not None else db_path()
    if str(target) != ":memory:":
        target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(target, autocommit=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    migrate(conn)
    return conn


def migrate(conn: sqlite3.Connection) -> int:
    """Apply migrations newer than the database's user_version; return the new version."""
    (version,) = conn.execute("PRAGMA user_version").fetchone()
    for number, sql in enumerate(MIGRATIONS[version:], start=version + 1):
        conn.executescript(sql)
        conn.execute(f"PRAGMA user_version = {number}")
        conn.commit()
    return len(MIGRATIONS)
