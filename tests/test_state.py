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


def _state(cwd: Path, cmd: str, path: Path, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(SCRIPT), cmd, str(path)],
        cwd=cwd,
        check=check,
        capture_output=True,
        text=True,
        env=_env(),
    )


@pytest.fixture
def work(tmp_path: Path) -> Path:
    """A repository whose origin is an empty one next to it."""
    work = tmp_path / "work"
    _git(tmp_path, "init", "--quiet", "--bare", str(tmp_path / "remote.git"))
    _git(tmp_path, "init", "--quiet", str(work))
    _git(work, "remote", "add", "origin", str(tmp_path / "remote.git"))
    return work


def test_restored_database_keeps_its_migration_version(work: Path) -> None:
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


def test_the_first_run_starts_without_a_state_branch(work: Path) -> None:
    path = work / "data" / "app.db"
    assert "no state branch yet" in _state(work, "restore", path).stdout
    assert not path.exists()


def test_an_unreachable_remote_is_not_taken_for_a_missing_branch(
    work: Path, tmp_path: Path
) -> None:
    path = work / "data" / "app.db"
    db.connect(path).close()
    _state(work, "save", path)
    remote = tmp_path / "remote.git"
    remote.rename(tmp_path / "away.git")

    # Both fail, so a run stops here instead of starting afresh and saving that.
    for cmd in ("restore", "save"):
        result = _state(work, cmd, path, check=False)
        assert result.returncode != 0, cmd
        assert "could not read state from origin" in result.stderr
    assert path.exists()  # the database at hand is left alone
