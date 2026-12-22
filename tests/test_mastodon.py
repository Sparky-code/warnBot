from __future__ import annotations

import httpx
import pytest

from warnbot.mastodon import account, post_status, upload_image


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


@pytest.mark.parametrize("status", [401, 422, 503])
def test_a_refused_post_is_an_error(monkeypatch: pytest.MonkeyPatch, status: int) -> None:
    monkeypatch.setenv("MASTODON_HOST", "https://mastodon.example")
    monkeypatch.setenv("MASTODON_TOKEN", "secret")
    answer = httpx.Response(status, json={"error": "no"})
    client = httpx.Client(transport=httpx.MockTransport(lambda _: answer))
    with pytest.raises(httpx.HTTPStatusError):
        post_status("hello", client=client)


def test_uploads_a_picture_and_waits_until_it_is_ready(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MASTODON_HOST", "https://mastodon.example")
    monkeypatch.setenv("MASTODON_TOKEN", "secret")
    monkeypatch.setattr("warnbot.mastodon.time.sleep", lambda _: None)
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.method == "POST":
            return httpx.Response(202, json={"id": "5", "url": None})
        return httpx.Response(200, json={"id": "5", "url": "https://files.example/5.png"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    assert upload_image(b"\x89PNG", "a map", client=client) == "5"
    upload, poll = seen
    assert str(upload.url) == "https://mastodon.example/api/v2/media"
    assert b'name="description"\r\n\r\na map' in upload.read()
    assert str(poll.url) == "https://mastodon.example/api/v1/media/5"


def test_posts_with_pictures(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MASTODON_HOST", "https://mastodon.example")
    monkeypatch.setenv("MASTODON_TOKEN", "secret")
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"id": "42"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    post_status("hello", client=client, media_ids=["5"])
    assert seen[0].content == b"status=hello&media_ids%5B%5D=5"
