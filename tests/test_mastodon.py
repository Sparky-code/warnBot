from __future__ import annotations

import httpx
import pytest

from warnbot.mastodon import account, post_status


def test_posts_with_token_and_idempotency_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MASTODON_HOST", "https://mastodon.example/")
    monkeypatch.setenv("MASTODON_TOKEN", "secret")
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"id": "42"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    assert post_status("hello", idempotency_key="k1", client=client) == {"id": "42"}
    [req] = seen
    assert str(req.url) == "https://mastodon.example/api/v1/statuses"
    assert req.headers["Authorization"] == "Bearer secret"
    assert req.headers["Idempotency-Key"] == "k1"
    assert req.content == b"status=hello"


def test_needs_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MASTODON_HOST", raising=False)
    with pytest.raises(RuntimeError, match="MASTODON_HOST"):
        post_status("hello")


def test_account_names_the_token_owner(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MASTODON_HOST", "https://mastodon.example")
    monkeypatch.setenv("MASTODON_TOKEN", "secret")

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/v1/accounts/verify_credentials"
        return httpx.Response(200, json={"username": "warnbot"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    assert account(client) == "@warnbot@mastodon.example"


def test_lists_every_post_without_the_token(monkeypatch: pytest.MonkeyPatch) -> None:
    from warnbot.mastodon import statuses

    monkeypatch.setenv("MASTODON_HOST", "https://mastodon.example")
    monkeypatch.setenv("MASTODON_TOKEN", "secret")
    pages = {None: [{"id": "3"}, {"id": "2"}], "2": [{"id": "1"}], "1": []}
    asked: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/accounts/verify_credentials":
            return httpx.Response(200, json={"id": "9", "username": "warnbot"})
        asked.append(request)
        assert request.url.path == "/api/v1/accounts/9/statuses"
        return httpx.Response(200, json=pages[request.url.params.get("max_id")])

    client = httpx.Client(transport=httpx.MockTransport(handler))
    assert [p["id"] for p in statuses(client=client)] == ["3", "2", "1"]
    # the token lacks read:statuses, which Mastodon would demand of it here
    assert all("Authorization" not in request.headers for request in asked)


def test_deletes_a_post_and_reports_the_rate_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    from warnbot.mastodon import RateLimited, delete_status

    monkeypatch.setenv("MASTODON_HOST", "https://mastodon.example")
    monkeypatch.setenv("MASTODON_TOKEN", "secret")
    answers = [
        httpx.Response(200, json={}),
        httpx.Response(404),
        httpx.Response(429, headers={"X-RateLimit-Reset": "2026-12-13T06:00:00Z"}),
    ]
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return answers[len(seen) - 1]

    client = httpx.Client(transport=httpx.MockTransport(handler))
    delete_status("5", client=client)
    delete_status("6", client=client)  # already gone: not an error
    with pytest.raises(RateLimited, match="2026-12-13T06:00:00Z"):
        delete_status("7", client=client)
    assert [(r.method, r.url.path) for r in seen] == [
        ("DELETE", "/api/v1/statuses/5"),
        ("DELETE", "/api/v1/statuses/6"),
        ("DELETE", "/api/v1/statuses/7"),
    ]
    assert seen[0].headers["Authorization"] == "Bearer secret"
