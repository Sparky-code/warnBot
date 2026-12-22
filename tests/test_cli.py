from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from typer.testing import CliRunner

from tests.conftest import Clock, make_report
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
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mastodon: Mastodon
) -> None:
    records = [
        {"job_site_name": "Acme Corp", "notice_date": "2026-12-01T00:00:00.000",
         "total_layoff_number": "120", "county_name": "Travis", "city_name": "Austin"},
    ]  # fmt: skip
    data = tmp_path / "tx.json"
    data.write_text(json.dumps(records), encoding="utf-8")
    assert runner.invoke(app, ["run", "--state", "TX", "--file", str(data)]).exit_code == 0

    posted = mastodon.posts
    monkeypatch.setenv("WARNBOT_SITE_URL", "https://example.org/w/")
    args = ["weekly", "--week", "2026-12-01", "--by", "notice"]
    dry = runner.invoke(app, [*args, "--dry-run"])
    assert dry.exit_code == 0 and "1. Acme Corp, TX: 120" in dry.output and posted == []
    assert runner.invoke(app, args).exit_code == 0
    assert runner.invoke(app, args).exit_code == 0  # a second time posts nothing
    assert "already posted" in runner.invoke(app, ["status"]).output
    assert len(posted) == 1 and "All of them: https://example.org/w/" in posted[0][0]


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


class Mastodon:
    """Stands in for mastodon.post_status and upload_image; `error` makes the
    next posts fail, `upload_error` the next uploads."""

    def __init__(self) -> None:
        self.posts: list[tuple[str, str]] = []
        self.media: list[list[str]] = []  # each post's pictures
        self.uploads: list[tuple[bytes, str]] = []
        self.error: Exception | None = None
        self.upload_error: Exception | None = None

    def __call__(
        self, text: str, idempotency_key: str, media_ids: list[str] | None = None
    ) -> dict[str, str]:
        if self.error:
            raise self.error
        self.posts.append((text, idempotency_key))
        self.media.append(list(media_ids or []))
        return {"id": str(len(self.posts)), "url": "https://mastodon.example/1"}

    def upload(self, png: bytes, description: str) -> str:
        if self.upload_error:
            raise self.upload_error
        self.uploads.append((png, description))
        return f"m{len(self.uploads)}"


@pytest.fixture
def mastodon(monkeypatch: pytest.MonkeyPatch) -> Mastodon:
    fake = Mastodon()
    monkeypatch.setattr("warnbot.mastodon.post_status", fake)
    monkeypatch.setattr("warnbot.mastodon.upload_image", fake.upload)
    return fake


@pytest.fixture
def texas_run(tmp_path: Path, clock: Clock) -> Callable[..., None]:
    """Record Texas at a given time, its dataset listing these companies."""

    def record(now: str, **companies: int) -> None:
        clock(now)
        data = tmp_path / "tx.json"
        records = [
            {"job_site_name": name, "notice_date": "2026-12-10T00:00:00.000",
             "total_layoff_number": str(count), "city_name": "Austin"}
            for name, count in companies.items()
        ]  # fmt: skip
        data.write_text(json.dumps(records), encoding="utf-8")
        result = runner.invoke(app, ["run", "--state", "TX", "--file", str(data)])
        assert result.exit_code == 0, result.output

    return record


def test_the_scheduled_weekly_post_holds_what_was_new_last_week(
    texas_run: Callable[..., None], mastodon: Mastodon, clock: Clock
) -> None:
    # Texas is first read during the week: what it listed then is its history, not news.
    texas_run("2026-12-15T06:30:00+00:00", Backlog=5000)
    texas_run("2026-12-17T06:30:00+00:00", Backlog=5000, Newco=73)
    clock("2026-12-21T06:30:00+00:00")  # the Monday after
    assert runner.invoke(app, ["weekly"]).exit_code == 0
    [(text, key)] = mastodon.posts
    assert text.startswith(
        "WARN layoff notices, week of Dec 14: 1 company in 1 state, 73 employees."
    )
    assert "1. Newco, TX: 73" in text and "Backlog" not in text
    assert key == "warnbot-weekly:2026-W51"  # Mastodon drops a repeat with the same key


def test_the_weekly_post_carries_the_week_s_map(
    texas_run: Callable[..., None], mastodon: Mastodon, clock: Clock, tmp_path: Path
) -> None:
    texas_run("2026-12-15T06:30:00+00:00", Backlog=5000)
    texas_run("2026-12-17T06:30:00+00:00", Backlog=5000, Newco=73)
    clock("2026-12-21T06:30:00+00:00")
    saved = tmp_path / "week.png"
    result = runner.invoke(app, ["weekly", "--dry-run", "--picture", str(saved)])
    assert result.exit_code == 0 and mastodon.uploads == []
    assert saved.read_bytes().startswith(b"\x89PNG")
    assert "1 companies, with the map" in runner.invoke(app, ["status"]).output

    assert runner.invoke(app, ["weekly"]).exit_code == 0
    [(png, alt)] = mastodon.uploads
    assert png == saved.read_bytes()
    assert "week of Dec 14 to 20, 2026" in alt and "Texas 73 employees" in alt
    assert mastodon.media == [["m1"]]


def test_a_map_that_cannot_be_uploaded_leaves_the_post_without_it(
    texas_run: Callable[..., None], mastodon: Mastodon, clock: Clock
) -> None:
    texas_run("2026-12-15T06:30:00+00:00", Backlog=5000)
    texas_run("2026-12-17T06:30:00+00:00", Backlog=5000, Newco=73)
    clock("2026-12-21T06:30:00+00:00")
    mastodon.upload_error = httpx.HTTPError("HTTP 422")
    assert runner.invoke(app, ["weekly"]).exit_code == 0
    assert len(mastodon.posts) == 1 and mastodon.media == [[]]


def test_a_corrected_week_is_posted_again_once(
    texas_run: Callable[..., None], mastodon: Mastodon, clock: Clock
) -> None:
    texas_run("2026-12-15T06:30:00+00:00", Backlog=5000)
    texas_run("2026-12-17T06:30:00+00:00", Backlog=5000, Newco=73)
    clock("2026-12-21T06:30:00+00:00")
    assert runner.invoke(app, ["weekly"]).exit_code == 0
    assert runner.invoke(app, ["weekly", "--corrected"]).exit_code != 0  # which week?

    args = ["weekly", "--week", "2026-12-15", "--corrected"]
    assert runner.invoke(app, args).exit_code == 0
    assert runner.invoke(app, args).exit_code == 0  # a second time posts nothing
    first, (text, key) = mastodon.posts
    assert text.startswith("Corrected: WARN layoff notices, week of Dec 14: 1 company")
    assert key == "warnbot-weekly:2026-W51:corrected" and first[1] != key
    assert "correction already posted" in runner.invoke(app, ["status"]).output
    assert runner.invoke(app, ["weekly"]).exit_code == 0  # the scheduled post stays done
    assert len(mastodon.posts) == 2


def test_a_weekly_post_that_fails_is_tried_again(
    texas_run: Callable[..., None], mastodon: Mastodon, clock: Clock
) -> None:
    texas_run("2026-12-15T06:30:00+00:00", Backlog=5000)
    texas_run("2026-12-17T06:30:00+00:00", Backlog=5000, Newco=73)
    clock("2026-12-21T06:30:00+00:00")
    mastodon.error = RuntimeError("HTTP 503")
    assert runner.invoke(app, ["weekly"]).exit_code == 1
    assert "FAILED  HTTP 503" in runner.invoke(app, ["status"]).output

    mastodon.error = None
    clock("2026-12-22T06:30:00+00:00")
    assert runner.invoke(app, ["weekly"]).exit_code == 0
    assert len(mastodon.posts) == 1 and "week of Dec 14" in mastodon.posts[0][0]


def test_a_week_with_nothing_new_posts_nothing(
    texas_run: Callable[..., None], mastodon: Mastodon, clock: Clock
) -> None:
    texas_run("2026-12-15T06:30:00+00:00", Backlog=5000)
    clock("2026-12-21T06:30:00+00:00")
    assert runner.invoke(app, ["weekly"]).exit_code == 0
    assert mastodon.posts == []
    assert "nothing to post" in runner.invoke(app, ["status"]).output


def test_the_site_leads_with_the_last_complete_week_and_compares_it(
    texas_run: Callable[..., None], tmp_path: Path, clock: Clock
) -> None:
    texas_run("2026-12-07T06:30:00+00:00", Backlog=5000)
    texas_run("2026-12-09T06:30:00+00:00", Backlog=5000, Before=41)
    texas_run("2026-12-17T06:30:00+00:00", Backlog=5000, Before=41, Newco=73)
    clock("2026-12-21T06:30:00+00:00")
    assert runner.invoke(app, ["site", "--out", str(tmp_path / "public")]).exit_code == 0
    page = (tmp_path / "public" / "index.html").read_text(encoding="utf-8")
    assert "Week of 14 December 2026" in page and "This week so far" not in page
    assert "41 the week before" in page
