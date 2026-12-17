"""Finding and downloading California's report, as EDD's site answers (or does not)."""

from __future__ import annotations

import httpx
import pytest

from warnbot import fetch

# The link as the EDD WARN page writes it: relative, and renamed between fiscal years.
PAGE = '<p><a href="/siteassets/files/jobs_and_training/warn/warn_report2.xlsx">WARN Report</a></p>'


def client(answer: httpx.Response | Exception) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["User-Agent"] == fetch.USER_AGENT
        if isinstance(answer, Exception):
            raise answer
        return answer

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_the_report_link_is_read_from_the_page() -> None:
    assert fetch.find_report_url(client(httpx.Response(200, text=PAGE))) == (
        "https://edd.ca.gov/siteassets/files/jobs_and_training/warn/warn_report2.xlsx"
    )


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(200, text="<p>The report has moved.</p>"),
        httpx.Response(403),  # what EDD answers GitHub's runners
        httpx.ConnectTimeout("timed out"),
    ],
    ids=["no link", "refused", "timeout"],
)
def test_the_last_known_address_is_used_when_the_page_gives_none(
    answer: httpx.Response | Exception,
) -> None:
    assert fetch.find_report_url(client(answer)) == fetch.FALLBACK_URL


def test_a_download_gives_the_bytes_and_a_refusal_is_an_error() -> None:
    assert fetch.download(
        "https://relay.example/r", client(httpx.Response(200, content=b"PK"))
    ) == (b"PK")
    with pytest.raises(httpx.HTTPStatusError):
        fetch.download("https://relay.example/r", client(httpx.Response(502)))
