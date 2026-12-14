"""Vermont: the WARN search of Vermont JobLink.

The Department of Labor's WARN page
(labor.vermont.gov/warn-act-and-notice-potential-layoffs-act) holds no
notices; it links to the WARN search of Vermont JobLink, the state's job
bank, run for the department on vermontjoblink.com. That search is the
JobLink product several states share, read by `joblink.py`, which
describes the list. Vermont's own Notice of Potential Layoffs Act notices
may be listed there too; nothing in the list tells them apart.

The department's robots.txt bars AI crawlers by name and allows ordinary
bots; warnBot reads the job bank as an ordinary bot. Vermont is one
workforce area, so the region says only that.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from warnbot.sources import joblink

SITE = joblink.Site(state="VT", name="Vermont", root="https://www.vermontjoblink.com", zips=("05",))
STATE = SITE.state
PAGE = SITE.page


def load(
    url: str | None = None, file: str | Path | None = None
) -> tuple[list[dict[str, Any]], str]:
    return joblink.load(SITE, url, file)


def details(ref: str) -> dict[str, Any]:
    return joblink.details(SITE, ref)
