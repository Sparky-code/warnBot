from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from tests.conftest import make_report
from warnbot import sources
from warnbot.cli import app

runner = CliRunner()


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("WARNBOT_DB", str(tmp_path / "app.db"))
    monkeypatch.delenv("NTFY_URL", raising=False)
    monkeypatch.delenv("WARNBOT_REPORT_URL", raising=False)


@pytest.fixture
def report(tmp_path: Path, report_rows: list[list[Any]]) -> Path:
    path = tmp_path / "report.xlsx"
    path.write_bytes(make_report(report_rows))
    return path


def test_dry_run_then_status(report: Path) -> None:
    result = runner.invoke(app, ["run", "--dry-run", "--file", str(report)])
    assert result.exit_code == 0, result.output
    assert "First run: seeded 3 existing notices" in result.output
    status = runner.invoke(app, ["status"])
    assert "notices: none" in status.output  # the dry run changed nothing
    assert "ok (dry run)  seeded 3 notices from 5 rows" in status.output


def test_first_real_run_seeds(report: Path) -> None:
    assert runner.invoke(app, ["run", "--file", str(report)]).exit_code == 0
    assert "notices: seeded 3" in runner.invoke(app, ["status"]).output


def test_report_url_comes_from_the_environment(
    report: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from warnbot import fetch

    asked: list[str] = []

    def fake_download(url: str) -> bytes:
        asked.append(url)
        return report.read_bytes()

    def no_discovery() -> str:
        raise AssertionError("the EDD page must not be read when a report URL is set")

    monkeypatch.setattr(fetch, "download", fake_download)
    monkeypatch.setattr(fetch, "find_report_url", no_discovery)
    monkeypatch.setenv("WARNBOT_REPORT_URL", "https://relay.example/report")
    result = runner.invoke(app, ["run", "--dry-run"])
    assert result.exit_code == 0, result.output
    assert asked == ["https://relay.example/report"]

    # a local file still wins over the environment
    assert runner.invoke(app, ["run", "--dry-run", "--file", str(report)]).exit_code == 0
    assert len(asked) == 1


def test_a_bad_report_fails_the_run(tmp_path: Path) -> None:
    bad = tmp_path / "bad.xlsx"
    bad.write_bytes(b"not a workbook")
    result = runner.invoke(app, ["run", "--file", str(bad)])
    assert result.exit_code == 1
    assert "FAILED" in runner.invoke(app, ["status"]).output


def test_rejects_a_zero_cap() -> None:
    assert runner.invoke(app, ["run", "--max", "0"]).exit_code != 0


def test_intro_posts_once(monkeypatch: pytest.MonkeyPatch) -> None:
    from warnbot import format as fmt

    posted: list[str] = []

    def fake_post(text: str, idempotency_key: str | None = None) -> dict[str, Any]:
        posted.append(text)
        return {"id": "7", "url": "https://mastodon.example/@warnbot/7"}

    monkeypatch.setattr("warnbot.mastodon.post_status", fake_post)
    dry = runner.invoke(app, ["intro", "--dry-run"])
    assert dry.exit_code == 0, dry.output
    assert posted == []
    assert "Hello!" in dry.output

    first = runner.invoke(app, ["intro"])
    assert first.exit_code == 0, first.output
    assert "posted the intro: https://mastodon.example/@warnbot/7" in first.output
    again = runner.invoke(app, ["intro"])
    assert "intro already posted (status 7)" in again.output
    assert posted == [fmt.INTRO]


def test_intro_fits_a_post() -> None:
    from warnbot.format import INTRO, MAX_LENGTH

    assert len(INTRO) <= MAX_LENGTH


def test_an_unknown_state_is_refused() -> None:
    result = runner.invoke(app, ["run", "--state", "ZZ", "--dry-run"])
    assert result.exit_code != 0
    assert "No source for state" in result.output


def test_the_report_url_setting_is_californias_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from warnbot.sources import tx

    asked: list[str | None] = []

    def fake_load(url: str | None, file: object) -> tuple[list[dict[str, object]], str]:
        asked.append(url)
        return [], "fake"

    monkeypatch.setenv("WARNBOT_REPORT_URL", "https://relay.example/report")
    monkeypatch.setattr(
        "warnbot.sources.SOURCES",
        {"TX": sources.Source("TX", "TWC", tx.PAGE, fake_load)},
    )
    result = runner.invoke(app, ["run", "--state", "tx"])
    assert result.exit_code == 0, result.output
    assert asked == [None]


def test_a_failed_run_names_its_state(tmp_path: Path) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text("{}", encoding="utf-8")
    assert runner.invoke(app, ["run", "--state", "tx", "--file", str(bad)]).exit_code == 1
    status = runner.invoke(app, ["status"]).output
    assert "run TX" in status and "FAILED" in status


def test_weekly_shows_the_post_and_posts_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json

    records = [
        {"job_site_name": "Acme Corp", "notice_date": "2026-12-01T00:00:00.000",
         "total_layoff_number": "120", "county_name": "Travis", "city_name": "Austin"},
    ]  # fmt: skip
    data = tmp_path / "tx.json"
    data.write_text(json.dumps(records), encoding="utf-8")
    assert runner.invoke(app, ["run", "--state", "TX", "--file", str(data)]).exit_code == 0

    posted: list[str] = []

    def fake_post(text: str, idempotency_key: str) -> dict[str, str]:
        posted.append(text)
        return {"id": "9", "url": "https://mastodon.example/9"}

    monkeypatch.setattr("warnbot.mastodon.post_status", fake_post)
    monkeypatch.setenv("WARNBOT_SITE_URL", "https://example.org/w/")
    args = ["weekly", "--week", "2026-12-01", "--by", "notice"]
    dry = runner.invoke(app, [*args, "--dry-run"])
    assert dry.exit_code == 0 and "1. Acme Corp, TX: 120" in dry.output and posted == []
    assert runner.invoke(app, args).exit_code == 0
    assert runner.invoke(app, args).exit_code == 0  # a second time posts nothing
    assert "already posted" in runner.invoke(app, ["status"]).output
    assert len(posted) == 1 and "All of them: https://example.org/w/" in posted[0]


def test_site_builds_from_the_state(tmp_path: Path) -> None:
    result = runner.invoke(app, ["site", "--out", str(tmp_path / "public")])
    assert result.exit_code == 0, result.output
    assert (tmp_path / "public" / "index.html").exists()
    assert (tmp_path / "public" / "feed.xml").exists()


def test_weeks_before_the_weekly_post_began_are_left_alone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import datetime as dt

    from warnbot import weekly

    def no_post(text: str, idempotency_key: str) -> dict[str, str]:
        raise AssertionError("nothing may be posted for a week before the start")

    monkeypatch.setattr("warnbot.mastodon.post_status", no_post)
    monkeypatch.setattr(weekly, "FIRST_WEEK", dt.date(2999, 1, 4))
    assert runner.invoke(app, ["weekly"]).exit_code == 0
    assert "before the weekly post began" in runner.invoke(app, ["status"]).output


def test_reset_deletes_oldest_first_and_forgets_the_intro(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from warnbot import db, mastodon

    posts = [
        {"id": str(n), "created_at": f"2026-12-0{n}T10:00:00Z", "url": f"u/{n}"} for n in (3, 2, 1)
    ]
    deleted: list[str] = []
    monkeypatch.setattr(mastodon, "statuses", lambda: [p for p in posts if p["id"] not in deleted])
    monkeypatch.setattr(mastodon, "delete_status", deleted.append)
    conn = db.connect()
    conn.execute("INSERT INTO announcements (key, status_id) VALUES ('intro', '1')")
    conn.commit()
    conn.close()

    dry = runner.invoke(app, ["reset", "--dry-run", "--max", "2"])
    assert dry.exit_code == 0, dry.output
    assert "would delete 2 of 3 posts" in dry.output and deleted == []

    first = runner.invoke(app, ["reset", "--max", "2"])
    assert first.exit_code == 0, first.output
    assert deleted == ["1", "2"]  # oldest first
    assert "deleted 2 posts; 1 left" in first.output and "forgot intro" in first.output

    second = runner.invoke(app, ["reset", "--max", "2"])
    assert deleted == ["1", "2", "3"]
    assert "the account has no posts" in second.output
    conn = db.connect()
    assert conn.execute("SELECT COUNT(*) FROM announcements").fetchone()[0] == 0
    conn.close()


def test_reset_stops_at_the_rate_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    from warnbot import mastodon

    posts = [{"id": str(n), "created_at": "2026-12-02T10:00:00Z"} for n in (2, 1)]
    calls: list[str] = []

    def delete(status_id: str) -> None:
        calls.append(status_id)
        if len(calls) == 2:
            raise mastodon.RateLimited("2026-12-13T06:00:00Z")

    monkeypatch.setattr(mastodon, "statuses", lambda: posts)
    monkeypatch.setattr(mastodon, "delete_status", delete)
    result = runner.invoke(app, ["reset"])
    assert result.exit_code == 0, result.output
    assert (
        "deleted 1 posts; the instance stopped deletions until 2026-12-13T06:00:00Z"
        in result.output
    )
    assert "1 left" in result.output
