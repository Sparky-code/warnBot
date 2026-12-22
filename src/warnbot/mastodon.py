"""Post a status to Mastodon. Settings: MASTODON_HOST, MASTODON_TOKEN."""

from __future__ import annotations

import os
import time
from typing import Any

import httpx


def _settings() -> tuple[str, str]:
    host = os.environ.get("MASTODON_HOST", "").rstrip("/")
    token = os.environ.get("MASTODON_TOKEN", "")
    if not host or not token:
        raise RuntimeError("MASTODON_HOST and MASTODON_TOKEN must be set")
    return host, token


def account(client: httpx.Client | None = None) -> str:
    """The handle (@user@host) the token posts as; checks the token without posting."""
    host, token = _settings()
    http = client or httpx.Client(timeout=30)
    r = http.get(
        f"{host}/api/v1/accounts/verify_credentials",
        headers={"Authorization": f"Bearer {token}"},
    )
    r.raise_for_status()
    return f"@{r.json()['username']}@{httpx.URL(host).host}"


def upload_image(
    png: bytes,
    description: str,
    client: httpx.Client | None = None,
    wait: float = 30,
) -> str:
    """Upload a PNG with its alt text; returns the media id to post it with.

    Mastodon may answer 202 and process the picture in the background; this
    waits (up to `wait` seconds) until it is ready, as a status cannot carry
    it before.
    """
    host, token = _settings()
    headers = {"Authorization": f"Bearer {token}"}
    http = client or httpx.Client(timeout=60)
    r = http.post(
        f"{host}/api/v2/media",
        files={"file": ("week.png", png, "image/png")},
        data={"description": description},
        headers=headers,
    )
    r.raise_for_status()
    media: dict[str, Any] = r.json()
    deadline = time.monotonic() + wait
    while r.status_code == 202 or not media.get("url"):
        if time.monotonic() > deadline:
            raise RuntimeError(f"Mastodon still processing picture {media['id']} after {wait}s")
        time.sleep(1)
        r = http.get(f"{host}/api/v1/media/{media['id']}", headers=headers)
        r.raise_for_status()
        media = r.json()
    return str(media["id"])


def post_status(
    text: str,
    idempotency_key: str | None = None,
    client: httpx.Client | None = None,
    media_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Post a status (toot) to the configured Mastodon instance.

    With `idempotency_key`, Mastodon ignores a repeat of the same request for
    an hour, so retrying after a timeout cannot post twice. `media_ids` are
    pictures uploaded with upload_image.
    """
    host, token = _settings()
    headers = {"Authorization": f"Bearer {token}"}
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key
    http = client or httpx.Client(timeout=30)
    data: dict[str, Any] = {"status": text}
    if media_ids:
        data["media_ids[]"] = media_ids
    r = http.post(f"{host}/api/v1/statuses", data=data, headers=headers)
    r.raise_for_status()
    result: dict[str, Any] = r.json()
    return result
