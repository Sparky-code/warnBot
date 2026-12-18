"""Talks to the agencies' sites; run with `uv run pytest -m live`. Never posts.

One state: `uv run pytest -m live -k TX`.
"""

from __future__ import annotations

import pytest

from tests.test_every_source import STATES, check_rows
from warnbot import fetch, sources

pytestmark = pytest.mark.live


def test_the_edd_page_links_the_report() -> None:
    assert fetch.find_report_url().endswith(".xlsx")


@pytest.mark.parametrize("state", STATES)
def test_a_states_source_answers(state: str) -> None:
    rows, _ = sources.get(state).load(None, None)
    check_rows(state, rows)
