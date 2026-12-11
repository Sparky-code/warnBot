"""Where WARN notices come from: one source per state.

Each source reads its state agency's own publication and returns rows in the
shape store.py records (the keys of store.ROW_FIELDS, plus "state"). Sources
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

from warnbot.sources import ca, tx

Rows = list[dict[str, Any]]


@dataclass(frozen=True)
class Source:
    state: str  # USPS code, such as "CA"
    agency: str
    page: str  # the agency's public WARN page
    # (url, file) -> (rows, where they came from). Both optional: with
    # neither, the source finds its report itself.
    load: Callable[[str | None, str | Path | None], tuple[Rows, str]]
    # False: notices are recorded but never posted. A state starts this way;
    # posting it needs post text that fits the state and the owner's go-ahead.
    posts: bool = False


SOURCES: dict[str, Source] = {
    "CA": Source(
        state="CA",
        agency="California Employment Development Department",
        page=ca.PAGE,
        load=ca.load,
        posts=True,
    ),
    "TX": Source(
        state="TX",
        agency="Texas Workforce Commission",
        page=tx.PAGE,
        load=tx.load,
    ),
}


def get(state: str) -> Source:
    try:
        return SOURCES[state.upper()]
    except KeyError:
        raise ValueError(
            f"No source for state {state!r} (have: {', '.join(sorted(SOURCES))})"
        ) from None
