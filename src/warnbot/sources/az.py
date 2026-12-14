"""Arizona: the WARN search of Arizona Job Connection.

The Department of Economic Security lists the WARN notices it receives in
Arizona Job Connection (azjobconnection.gov), the state's own job bank,
which it runs under the ARIZONA@WORK name. The "WARN Search" there (PAGE) is
a form, and its answer is a table of 25 notices to a page with no file or
export behind it. A run sends the form's own search with one filter, the
notice date from 1 January of the year before, sorted by notice date the
way the table's own heading link sorts it, and follows each page's "Next"
link, two seconds apart: five requests for 112 notices when this was
written. Sorted oldest first, a notice filed during a run lands on the last
page. `read(since=None)` reads the whole list.

The search is the JobLink product several states share; `joblink.py`
reads it, and describes the list and how it is read. The host's robots.txt
keeps bots out of /search/jobs and /search/resumes only. The department's
own sites, des.az.gov and arizonaatwork.com, answer
automated requests with a Cloudflare challenge (403) and are never read.

Each record is one notice at one of an employer's sites:

    Employer       the company; its link leads to the record, /search/warn_lookups/843
    City, ZIP      of the address the employer gave, which for a company
                   based elsewhere is an office in another state
    LWIB Area      the local workforce area handling the notice, such as
                   "5 - ARIZONA@WORK - City of Phoenix"
    Notice Date    "Jan 14, 2025"
    WARN Type      "WARN" on every record the search returns

The number in a record's link is the system's own ID for it and is the
notice_ref here. A filing that covers three sites is three records with
three IDs, and so three notices, as for Illinois. A record the department
corrects keeps its ID, so a changed date or name becomes a further row of
the same notice and not a second notice.

The table has no number of workers, no layoff date and nothing that tells a
closure from a layoff, so those are empty. The number of workers and the
street address are on each record's own page, one request per notice (over
a hundred a run), which is why they are not read. The city and ZIP are
stored together as the address. The city is stored as the city only when
the ZIP is an Arizona one (85 or 86): "Oakland 94612" is where the company
is, not where the layoff is. The workforce area is stored as the region
("City of Phoenix"), and as the county too where it lies in one county. The
table holds no contact details.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

from warnbot.sources import joblink

SITE = joblink.Site(
    state="AZ",
    name="Arizona",
    root="https://www.azjobconnection.gov",
    zips=("85", "86"),
    counties={
        "city of phoenix": "Maricopa County",
        "maricopa county": "Maricopa County",
        "pima": "Pima County",
        "pinal": "Pinal County",
        "coconino county": "Coconino County",
        "santa cruz county": "Santa Cruz County",
        "yavapai county": "Yavapai County",
        "yuma county": "Yuma County",
    },
)
STATE = SITE.state
PAGE = SITE.page
LIST = SITE.list


def parse(html: str) -> list[dict[str, Any]]:
    return joblink.parse(SITE, html)


def read(since: dt.date | None, url: str | None = None) -> tuple[list[dict[str, Any]], int]:
    return joblink.read(SITE, since, url)


def load(
    url: str | None = None, file: str | Path | None = None
) -> tuple[list[dict[str, Any]], str]:
    return joblink.load(SITE, url, file)


def details(ref: str) -> dict[str, Any]:
    return joblink.details(SITE, ref)
