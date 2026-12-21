from __future__ import annotations

import sqlite3
from pathlib import Path

from warnbot import db


def test_connect_creates_the_file_and_applies_every_migration(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "app.db"
    conn = db.connect(path)
    assert path.exists()
    (version,) = conn.execute("PRAGMA user_version").fetchone()
    assert version == len(db.MIGRATIONS)


def test_migrate_is_idempotent(tmp_path: Path) -> None:
    conn = db.connect(tmp_path / "app.db")
    assert db.migrate(conn) == len(db.MIGRATIONS)
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert "runs" in tables


def test_rows_recorded_before_states_existed_become_california(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    for sql in db.MIGRATIONS[:3]:
        old.executescript(sql)
    old.execute(
        "INSERT INTO rows (row_key, notice_key, notice_date, company, first_seen)"
        " VALUES ('r', 'n', '2026-12-01', 'Acme', '2026-12-02')"
    )
    old.execute("INSERT INTO notices (notice_key, status, first_seen) VALUES ('n', 'posted', 'x')")
    old.execute("PRAGMA user_version = 3")
    old.commit()
    old.close()

    conn = db.connect(path)
    assert conn.execute("SELECT state FROM rows").fetchone()[0] == "CA"
    assert tuple(conn.execute("SELECT state, status FROM notices").fetchone()) == ("CA", "posted")


def test_virginias_repeated_rows_are_dropped(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    for sql in db.MIGRATIONS[:7]:
        old.executescript(sql)
    rows = [  # one notice recorded again each day with that day as its impact date
        ("a", "haynes", "2026-12-12", "2026-12-12T08:00:00"),
        ("b", "haynes", "2026-12-13", "2026-12-13T08:00:00"),
        ("c", "haynes", "2026-12-15", "2026-12-15T08:00:00"),
        ("d", "steady", "2027-02-08", "2026-12-15T08:00:00"),  # a real date, kept
    ]
    old.executemany(
        "INSERT INTO rows (row_key, notice_key, state, notice_date, effective_date, company,"
        " first_seen) VALUES (?, ?, 'VA', '2026-10-30', ?, 'X', ?)",
        rows,
    )
    old.execute("PRAGMA user_version = 7")
    old.commit()
    old.close()

    conn = db.connect(path)
    assert [r[0] for r in conn.execute("SELECT row_key FROM rows")] == ["d"]
