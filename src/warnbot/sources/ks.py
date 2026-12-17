"""Kansas: the WARN search of KANSASWORKS.

The Department of Commerce's WARN page
(kansascommerce.gov/program/workforce-services/warn/) holds no notices; it
links to the WARN search of KANSASWORKS, the state's job bank, run for the
department on kansasworks.com. That search is the JobLink product several
states share, read by `joblink.py`, which describes the list.

kansasworks.com answered requests from outside the United States with 403
and answers GitHub's runners. The workforce area is one of Kansas's five
local areas ("Workforce Partnership"), none of them a single county.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from warnbot.sources import joblink

SITE = joblink.Site(
    state="KS", name="Kansas", root="https://www.kansasworks.com", zips=("66", "67")
)
STATE = SITE.state
PAGE = SITE.page


def load(
    url: str | None = None, file: str | Path | None = None
) -> tuple[list[dict[str, Any]], str]:
    return joblink.load(SITE, url, file)


def details(ref: str) -> dict[str, Any]:
    return joblink.details(SITE, ref)
