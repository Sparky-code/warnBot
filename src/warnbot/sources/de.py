"""Delaware: the WARN search of Delaware JobLink.

The Department of Labor's Division of Employment and Training lists WARN
notices in Delaware JobLink, the state's job bank (joblink.delaware.gov;
www.joblink.delaware.gov redirects there). Its WARN search is the JobLink
product several states share, read by `joblink.py`, which describes the
list.

The host answered requests from outside the United States with 403 and
answers GitHub's runners. Delaware is one workforce area ("Statewide").
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from warnbot.sources import joblink

SITE = joblink.Site(
    state="DE", name="Delaware", root="https://joblink.delaware.gov", zips=("197", "198", "199")
)
STATE = SITE.state
PAGE = SITE.page


def load(
    url: str | None = None, file: str | Path | None = None
) -> tuple[list[dict[str, Any]], str]:
    return joblink.load(SITE, url, file)


def details(ref: str) -> dict[str, Any]:
    return joblink.details(SITE, ref)
