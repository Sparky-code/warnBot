"""A stand-in for the agencies' sites, so the tests send nothing."""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import httpx
import pytest

Answer = httpx.Response | Path  # a saved page or file is answered with status 200


def serve(
    monkeypatch: pytest.MonkeyPatch,
    answers: Sequence[Answer] | Answer | Callable[[httpx.Request], Answer],
) -> list[httpx.Request]:
    """Answer warnBot's requests; returns the requests, filled in as they arrive.

    `answers` is one answer per request in order, one for every request, or a
    function choosing it. The pauses between requests are skipped.
    """
    asked: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(request)
        if callable(answers):
            answer = answers(request)
        elif isinstance(answers, Sequence):
            assert len(asked) <= len(answers), f"a request too many: {request.url}"
            answer = answers[len(asked) - 1]
        else:
            answer = answers
        if isinstance(answer, Path):
            return httpx.Response(200, content=answer.read_bytes())
        return answer

    real = httpx.Client

    def client(**kwargs: Any) -> httpx.Client:
        return real(transport=httpx.MockTransport(handler), **kwargs)

    def get(url: str, *, follow_redirects: bool = False, **kwargs: Any) -> httpx.Response:
        with client(follow_redirects=follow_redirects) as http:
            return http.get(url, **kwargs)

    monkeypatch.setattr(httpx, "Client", client)
    monkeypatch.setattr(httpx, "get", get)
    monkeypatch.setattr(time, "sleep", lambda _: None)
    return asked


def urls(asked: list[httpx.Request]) -> list[str]:
    return [str(request.url) for request in asked]
