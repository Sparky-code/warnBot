"""ops/state.sh round trip against a throwaway git remote."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from warnbot import db

SCRIPT = Path(__file__).resolve().parent.parent / "ops" / "state.sh"

pytestmark = pytest.mark.skipif(
    shutil.which("sqlite3") is None or shutil.which("git") is None,
    reason="needs the sqlite3 and git command-line tools",
)


def _env() -> dict[str, str]:
    """The environment without git's own variables.

    A git hook (such as pre-push) exports GIT_DIR and friends; a child git
    would then act on the real repository instead of the throwaway one.
    """
    return {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, env=_env())


def _state(cwd: Path, cmd: str, path: Path) -> None:
    subprocess.run(
        ["bash", str(SCRIPT), cmd, str(path)],
        cwd=cwd,
        check=True,
        capture_output=True,
        env=_env(),
    )


def test_restored_database_keeps_its_migration_version(tmp_path: Path) -> None:
    remote = tmp_path / "remote.git"
    work = tmp_path / "work"
    _git(tmp_path, "init", "--quiet", "--bare", str(remote))
    _git(tmp_path, "init", "--quiet", str(work))
    _git(work, "remote", "add", "origin", str(remote))

    path = work / "data" / "app.db"
    conn = db.connect(path)
    conn.execute("INSERT INTO runs (job) VALUES ('run')")
    conn.commit()
    conn.close()

    _state(work, "save", path)
    path.unlink()
    _state(work, "restore", path)

    conn = db.connect(path)  # would fail with "table runs already exists"
    (version,) = conn.execute("PRAGMA user_version").fetchone()
    assert version == len(db.MIGRATIONS)
    assert conn.execute("SELECT count(*) FROM runs").fetchone()[0] == 1
