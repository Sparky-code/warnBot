"""Where WARN notices come from: one source per state.

Each source reads its state agency's own publication and returns rows in the
shape store.py records (the keys of store.ROW_FIELDS and EXTRA_FIELDS, plus
"state", and "notice_ref" or "date_precision" where they apply). Sources
are government sites only; aggregators are never read.

To add a state, write a module here with a SOURCE and register it in SOURCES.
Check first that the agency's site answers automated requests (EDD does not,
hence the relay in worker/).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from warnbot.sources import (
    ak,
    al,
    az,
    ca,
    dc,
    de,
    fl,
    ga,
    hi,
    ia,
    id_,
    il,
    in_,
    ks,
    ky,
    ma,
    md,
    me,
    ms,
    mt,
    nc,
    nd,
    ne,
    nj,
    ny,
    oh,
    or_,
    pa,
    ri,
    sc,
    sd,
    tx,
    ut,
    va,
    vt,
    wa,
    wi,
)

Rows = list[dict[str, Any]]


@dataclass(frozen=True)
class Source:
    state: str  # USPS code, such as "CA"
    agency: str
    page: str  # the agency's public WARN page
    # (url, file) -> (rows, where they came from). Both optional: with
    # neither, the source finds its report itself.
    load: Callable[[str | None, str | Path | None], tuple[Rows, str]]
    # False: notices are recorded but never posted one by one. Every state is
    # this way since 2026-12-11: the weekly post (weekly.py) and the site
    # replaced California's per-notice posts. The pipeline can still post a
    # source that sets this; doing so needs the owner's go-ahead.
    posts: bool = False
    # notice_ref -> fields from the notice's own page, for a state whose list
    # leaves out what the page has (the number of workers). Fetched once per
    # notice when it is first seen; see pipeline._with_details.
    details: Callable[[str], dict[str, Any]] | None = None
    details_cap: int = 30  # most pages fetched a run; the rest wait for the next
    # True: the state's first run fetches its notices' pages too, all of them,
    # so the history it records has counts. For a state whose list has few
    # pages to fetch (Hawaii's); the cap would hold some back to a later run,
    # which would then record them as new.
    details_first: bool = False


SOURCES: dict[str, Source] = {
    "AK": Source(
        state="AK",
        agency="Alaska Department of Labor and Workforce Development",
        page=ak.PAGE,
        load=ak.load,
    ),
    "AL": Source(
        state="AL",
        agency="Alabama Department of Workforce",
        page=al.PAGE,
        load=al.load,
    ),
    "AZ": Source(
        state="AZ",
        agency="Arizona Department of Economic Security",
        page=az.PAGE,
        load=az.load,
        details=az.details,
    ),
    "CA": Source(
        state="CA",
        agency="California Employment Development Department",
        page=ca.PAGE,
        load=ca.load,
    ),
    "DC": Source(
        state="DC",
        agency="DC Department of Employment Services",
        page=dc.PAGE,
        load=dc.load,
    ),
    "DE": Source(
        state="DE",
        agency="Delaware Department of Labor",
        page=de.PAGE,
        load=de.load,
        details=de.details,
    ),
    "FL": Source(
        state="FL",
        agency="FloridaCommerce",
        page=fl.PAGE,
        load=fl.load,
    ),
    "GA": Source(
        state="GA",
        agency="Technical College System of Georgia",
        page=ga.PAGE,
        load=ga.load,
    ),
    "HI": Source(
        state="HI",
        agency="Hawaii Department of Labor and Industrial Relations",
        page=hi.PAGE,
        load=hi.load,
        details=hi.details,
        details_first=True,
    ),
    "IA": Source(
        state="IA",
        agency="Iowa Workforce Development",
        page=ia.PAGE,
        load=ia.load,
    ),
    "ID": Source(
        state="ID",
        agency="Idaho Department of Labor",
        page=id_.PAGE,
        load=id_.load,
    ),
    "IL": Source(
        state="IL",
        agency="Illinois Department of Commerce and Economic Opportunity",
        page=il.PAGE,
        load=il.load,
    ),
    "IN": Source(
        state="IN",
        agency="Indiana Department of Workforce Development",
        page=in_.PAGE,
        load=in_.load,
    ),
    "KS": Source(
        state="KS",
        agency="Kansas Department of Commerce",
        page=ks.PAGE,
        load=ks.load,
        details=ks.details,
    ),
    "KY": Source(
        state="KY",
        agency="Kentucky Career Center",
        page=ky.PAGE,
        load=ky.load,
    ),
    "MA": Source(
        state="MA",
        agency="MassHire Department of Career Services",
        page=ma.PAGE,
        load=ma.load,
    ),
    "MD": Source(
        state="MD",
        agency="Maryland Department of Labor",
        page=md.PAGE,
        load=md.load,
    ),
    "ME": Source(
        state="ME",
        agency="Maine Department of Labor",
        page=me.PAGE,
        load=me.load,
        details=me.details,
    ),
    "MS": Source(
        state="MS",
        agency="Mississippi Department of Employment Security",
        page=ms.PAGE,
        load=ms.load,
    ),
    "MT": Source(
        state="MT",
        agency="Montana Department of Labor & Industry",
        page=mt.PAGE,
        load=mt.load,
    ),
    "NC": Source(
        state="NC",
        agency="North Carolina Department of Commerce",
        page=nc.PAGE,
        load=nc.load,
    ),
    "ND": Source(
        state="ND",
        agency="Job Service North Dakota",
        page=nd.PAGE,
        load=nd.load,
    ),
    "NE": Source(
        state="NE",
        agency="Nebraska Department of Labor",
        page=ne.PAGE,
        load=ne.load,
    ),
    "NJ": Source(
        state="NJ",
        agency="New Jersey Department of Labor and Workforce Development",
        page=nj.PAGE,
        load=nj.load,
    ),
    "NY": Source(
        state="NY",
        agency="New York State Department of Labor",
        page=ny.PAGE,
        load=ny.load,
    ),
    "OH": Source(
        state="OH",
        agency="Ohio Department of Job and Family Services",
        page=oh.PAGE,
        load=oh.load,
    ),
    "OR": Source(
        state="OR",
        agency="Oregon Higher Education Coordinating Commission",
        page=or_.PAGE,
        load=or_.load,
    ),
    "PA": Source(
        state="PA",
        agency="Pennsylvania Department of Labor & Industry",
        page=pa.PAGE,
        load=pa.load,
    ),
    "RI": Source(
        state="RI",
        agency="Rhode Island Department of Labor and Training",
        page=ri.PAGE,
        load=ri.load,
    ),
    "SC": Source(
        state="SC",
        agency="South Carolina Department of Employment and Workforce",
        page=sc.PAGE,
        load=sc.load,
    ),
    "SD": Source(
        state="SD",
        agency="South Dakota Department of Labor and Regulation",
        page=sd.PAGE,
        load=sd.load,
    ),
    "TX": Source(
        state="TX",
        agency="Texas Workforce Commission",
        page=tx.PAGE,
        load=tx.load,
    ),
    "UT": Source(
        state="UT",
        agency="Utah Department of Workforce Services",
        page=ut.PAGE,
        load=ut.load,
    ),
    "VA": Source(
        state="VA",
        agency="Virginia Works",
        page=va.PAGE,
        load=va.load,
    ),
    "VT": Source(
        state="VT",
        agency="Vermont Department of Labor",
        page=vt.PAGE,
        load=vt.load,
        details=vt.details,
    ),
    "WA": Source(
        state="WA",
        agency="Washington State Employment Security Department",
        page=wa.PAGE,
        load=wa.load,
    ),
    "WI": Source(
        state="WI",
        agency="Wisconsin Department of Workforce Development",
        page=wi.PAGE,
        load=wi.load,
    ),
}


def get(state: str) -> Source:
    try:
        return SOURCES[state.upper()]
    except KeyError:
        raise ValueError(
            f"No source for state {state!r} (have: {', '.join(sorted(SOURCES))})"
        ) from None
