"""Post to and tidy the Mastodon account. Settings: MASTODON_HOST, MASTODON_TOKEN."""

from __future__ import annotations

import os
from typing import Any

import httpx


def _settings() -> tuple[str, str]:
    host = os.environ.get("MASTODON_HOST", "").rstrip("/")
    token = os.environ.get("MASTODON_TOKEN", "")
    if not host or not token:
        raise RuntimeError("MASTODON_HOST and MASTODON_TOKEN must be set")
    return host, token


class RateLimited(Exception):
    """The instance refused a request for now; `reset` says when it takes them again."""

    def __init__(self, reset: str) -> None:
        super().__init__(f"rate limited until {reset or 'later'}")
        self.reset = reset


def _me(http: httpx.Client, host: str, token: str) -> dict[str, Any]:
    r = http.get(
        f"{host}/api/v1/accounts/verify_credentials",
        headers={"Authorization": f"Bearer {token}"},
    )
    r.raise_for_status()
    me: dict[str, Any] = r.json()
    return me


def account(client: httpx.Client | None = None) -> str:
    """The handle (@user@host) the token posts as; checks the token without posting."""
    host, token = _settings()
    http = client or httpx.Client(timeout=30)
    return f"@{_me(http, host, token)['username']}@{httpx.URL(host).host}"


def statuses(client: httpx.Client | None = None) -> list[dict[str, Any]]:
    """Every public post of the token's account, newest first.

    The list is read without the token: Mastodon refuses a token that lacks
    `read:statuses` here, and the bot's token has only `write:statuses` and
    `read:accounts`. The bot posts publicly, so nothing is missed.
    """
    host, token = _settings()
    http = client or httpx.Client(timeout=30)
    me = _me(http, host, token)
    found: list[dict[str, Any]] = []
    params: dict[str, str] = {"limit": "40"}
    while True:
        r = http.get(f"{host}/api/v1/accounts/{me['id']}/statuses", params=params)
        r.raise_for_status()
        page: list[dict[str, Any]] = r.json()
        if not page:
            return found
        found.extend(page)
        params["max_id"] = page[-1]["id"]


def delete_status(status_id: str, client: httpx.Client | None = None) -> None:
    """Delete one of the account's posts.

    mastodon.social allows about 30 deletions in 30 minutes; past that it
    answers 429 and this raises RateLimited with the time it resets.
    """
    host, token = _settings()
    http = client or httpx.Client(timeout=30)
    r = http.delete(
        f"{host}/api/v1/statuses/{status_id}",
        headers={"Authorization": f"Bearer {token}"},
    )
    if r.status_code == 429:
        raise RateLimited(r.headers.get("X-RateLimit-Reset", ""))
    if r.status_code == 404:
        return  # already gone
    r.raise_for_status()


def post_status(
    text: str, idempotency_key: str | None = None, client: httpx.Client | None = None
) -> dict[str, Any]:
    """Post a status (toot) to the configured Mastodon instance.

    With `idempotency_key`, Mastodon ignores a repeat of the same request for
    an hour, so retrying after a timeout cannot post twice.
    """
    host, token = _settings()
    headers = {"Authorization": f"Bearer {token}"}
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key
    http = client or httpx.Client(timeout=30)
    r = http.post(f"{host}/api/v1/statuses", data={"status": text}, headers=headers)
    r.raise_for_status()
    result: dict[str, Any] = r.json()
    return result
