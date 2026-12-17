"""Maine: the WARN search of Maine JobLink.

The Department of Labor lists WARN notices in Maine JobLink, the state's
job bank (joblink.maine.gov). Its WARN search is the JobLink product
several states share, read by `joblink.py`, which describes the list.

joblink.maine.gov answered requests from outside the United States with 403
and answers GitHub's runners. The workforce area is one of Maine's local
areas ("Coastal Counties Local Area 4"), none of them a single county.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from warnbot.sources import joblink

SITE = joblink.Site(state="ME", name="Maine", root="https://joblink.maine.gov", zips=("039", "04"))
STATE = SITE.state
PAGE = SITE.page


def load(
    url: str | None = None, file: str | Path | None = None
) -> tuple[list[dict[str, Any]], str]:
    return joblink.load(SITE, url, file)


def details(ref: str) -> dict[str, Any]:
    return joblink.details(SITE, ref)
