"""The weekly post: the ten largest layoffs of the week across every state.

One line per company per state, largest first, then a link to the site or
feed that has the rest and the day-by-day detail. A company with notices in
other states that week is marked with them.
"""

from __future__ import annotations

import datetime as dt

from warnbot.company import Group

MAX_LENGTH = 500  # Mastodon's default status limit
URL_LENGTH = 23  # Mastodon counts any link as this many characters
TOP = 10
# The first week the weekly post covers. Earlier weeks' notices went out one
# by one (California) or are history from a state's first run. The week of
# 2026-12-07 is left out too: most states were first loaded during it, so
# only three states' notices counted as new and the post would have been
# California's week, not the country's.
FIRST_WEEK = dt.date(2026, 12, 14)
TAGS = "#WARNAct #layoffs"


def week_of(day: dt.date) -> tuple[dt.date, dt.date]:
    """The Monday-to-Monday week before the week `day` is in: the last complete one."""
    monday = day - dt.timedelta(days=day.weekday())
    return monday - dt.timedelta(days=7), monday


def week_key(start: dt.date) -> str:
    year, week, _ = start.isocalendar()
    return f"weekly:{year}-W{week:02d}"


def _line(rank: int, group: Group, name: str) -> str:
    count = f"{group.employees:,}" if group.employees is not None else "?"
    also = f" (+{', '.join(group.other_states)})" if group.other_states else ""
    return f"{rank}. {name}, {group.state}{also}: {count}"


def format_week(groups: list[Group], start: dt.date, site: str | None = None) -> str:
    """A post of at most MAX_LENGTH characters for the week starting `start`.

    `groups` is company.group() of the week's rows. Company names are the
    only free-length part and are shortened evenly to fit.
    """
    known = [g.employees for g in groups if g.employees is not None]
    states = len({g.state for g in groups})
    companies = "1 company" if len(groups) == 1 else f"{len(groups)} companies"
    where = "1 state" if states == 1 else f"{states} states"
    head = (
        f"WARN layoff notices, week of {start:%b} {start.day}: "
        f"{companies} in {where}, {sum(known):,} employees."
    )
    top = groups[:TOP]
    more = len(groups) - len(top)
    rest = "All of them" if not more else f"{more} more and the detail"
    foot = f"{rest}: {site}\n{TAGS}" if site else TAGS
    foot_length = len(foot) - len(site) + URL_LENGTH if site else len(foot)
    if not top:
        return f"{head}\n{foot}"

    names = [g.name for g in top]
    fixed = sum(len(_line(i, g, "")) for i, g in enumerate(top, 1))
    room = MAX_LENGTH - len(head) - foot_length - fixed - len(top) - 3  # newlines, "Top:"
    limit = max(len(n) for n in names)
    while sum(min(len(n), limit) for n in names) > room and limit > 8:
        limit -= 1
    short = [n if len(n) <= limit else n[: limit - 1].rstrip(" ,.&") + "…" for n in names]
    lines = "\n".join(_line(i, g, n) for i, (g, n) in enumerate(zip(top, short, strict=True), 1))
    return f"{head}\n\n{lines}\n\n{foot}"


def length(text: str, site: str | None) -> int:
    """The post's length as Mastodon counts it."""
    return len(text) - len(site) + URL_LENGTH if site and site in text else len(text)
