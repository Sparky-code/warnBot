"""Which company a notice is about, and notices grouped by company.

Agencies record the name as filed, and one employer files under many: a
site in brackets ("Constellis, LLC (1060 N Eastern Ave.)"), a place after a
dash ("Pacific Gas and Electric Company - Rocklin"), a trading name, a store
number, an amendment label. `company_key` reduces a name to what those have
in common, so one employer's notices can be shown together. Grouping stays
within a state: an employer with notices in three states is three groups,
each noting the other two.

Nothing is ever dropped for being hard to identify. A name the rules cannot
simplify is its own company under its own key, and the name as filed is
always kept beside the key. Parents and subsidiaries are not resolved here
(Google and Waymo stay two companies); ALIASES is where a known link goes.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

# Key (as company_key makes it) -> the key of the company it belongs to. For
# links the rules cannot see: subsidiaries, renamings, agency misspellings.
ALIASES: dict[str, str] = {}

_SUFFIXES = {
    "inc",
    "incorporated",
    "llc",
    "llp",
    "lp",
    "ltd",
    "corp",
    "corporation",
    "co",
    "company",
    "pc",
    "pllc",
}
# Labels agencies put on a name as filed: "UPDATE 2 Acme" (Ohio), "Acme
# (Updated)" (Pennsylvania), "Acme Updated" (Texas), "*RESCINDED* Acme"
# (Maryland), "Acme (Rescission)" (New York), "Acme-rescinded" and "Acme
# *notice rescinded" (Virginia).
_LABEL = re.compile(
    r"^\s*(?:update(?:\s+\d+)?\s+|\*?rescinded\*?\s*)"
    r"|\s*\((?:rescission|updated)\)\s*$"
    r"|[\s*-]*(?:notice\s+)?rescinded\s*$"
    r"|\s+updated\s*$",
    re.IGNORECASE,
)
_TRADING = re.compile(r"\s(?:dba|d/b/a|doing business as)\s", re.IGNORECASE)
_DASHES = "-\u2013\u2014"  # hyphen, en dash, em dash
_SITE = re.compile(rf"\s[{_DASHES}@]\s|\s#\s?\d", re.IGNORECASE)
_STORE_NUMBER = re.compile(r"\s#?\d{2,}\s*$")
_DROPPED = str.maketrans("", "", "'\u2019.")  # Dreyer's, T.J., L.L.C.


def clean_name(name: str | None) -> str:
    """The name as filed without amendment labels, bracketed sites and trailing places.

    'UPDATE Acme Corp. (12 Main St) - Lodi' -> 'Acme Corp.'. Falls back to the
    name as filed when nothing would be left.
    """
    filed = " ".join(str(name or "").split())
    text = _LABEL.sub("", filed)
    text = re.sub(r"\(.*", "", text)
    text = _TRADING.split(text)[0]
    text = _SITE.split(text)[0]
    text = _STORE_NUMBER.sub("", text).strip(" ,-")
    return text or filed


def company_key(name: str | None) -> str:
    """A key shared by the names one employer files under; never empty for a non-empty name."""
    text = clean_name(name).lower().translate(_DROPPED)
    words = re.findall(r"[^\W_]+|&", text)
    while len(words) > 1 and words[-1] in _SUFFIXES:
        words.pop()
    if len(words) > 1 and words[0] == "the":
        words = words[1:]
    key = " ".join(words) or " ".join(str(name or "").lower().split())
    return ALIASES.get(key, key)


def _merge_longer_keys(keys: Iterable[str]) -> dict[str, str]:
    """Fold a key into a shorter one it starts with, among the keys given.

    'pacific gas and electric company antioch' joins 'pacific gas and
    electric' when both are present. The shorter key needs two words or
    more, so 'kaiser' does not swallow every name that starts with it.
    """
    known = sorted(set(keys), key=lambda k: (len(k.split()), k))
    target: dict[str, str] = {}
    for key in known:
        words = key.split()
        target[key] = key
        for size in range(2, len(words)):
            shorter = " ".join(words[:size])
            if shorter in target:
                target[key] = target[shorter]
                break
    return target


@dataclass
class Group:
    """One company's rows in one state, from the rows given to `group`."""

    key: str
    state: str
    name: str  # the shortest cleaned name among its rows
    names: list[str] = field(default_factory=list)  # every name as filed
    other_states: list[str] = field(default_factory=list)  # where else it has rows
    notices: int = 0
    sites: int = 0
    employees: int | None = None
    first_notice: str | None = None
    last_notice: str | None = None
    effective_from: str | None = None
    effective_to: str | None = None


# How agencies mark an update or an amendment in a row's type: "Updated"
# (Massachusetts), "Update 1: ..." (Wisconsin), "Amendment - Change in
# Number" (Iowa), "Layoff (amended)" (the District of Columbia).
_AMENDS = re.compile(r"\b(?:updat|amend|revis)", re.IGNORECASE)

# Or in the name as filed: "UPDATE Acme" and "UPDATE 2 Acme" (Ohio), "Acme
# (UPDATED)" (Pennsylvania), "Acme (Baytown) Updated" and "Acme (Updated
# March 2026)" (Texas), "Acme (updated from previous)" (Rhode Island); or,
# once, in the address ("**UPDATED TO REVISE AFFECTED TOTAL**, 1300 Morris
# Drive", Pennsylvania).
_AMENDS_NAME = re.compile(r"\b(?:updated?|amended|revised)\b", re.IGNORECASE)
_AMENDS_ADDRESS = re.compile(r"\*\*\s*updated?\b", re.IGNORECASE)

# Iowa's "Amendment - Additional Employees" gives only the workers added, not
# a new total: it adds to the notice, as a further site does.
_ADDS = re.compile(r"\badditional\b", re.IGNORECASE)

# A notice withdrawn: "Plant Closure (rescinded)" (Maryland's type), and in
# the name "*RESCINDED* Acme" (Maryland), "Acme (Rescission)" (New York),
# "Acme - Rescinded" (Virginia).
_RESCINDS = re.compile(r"rescind|rescission", re.IGNORECASE)


def rescinds(row: dict[str, Any]) -> bool:
    """True for a row that withdraws a notice: it and the notice count for nothing."""
    return any(_RESCINDS.search(str(row.get(f) or "")) for f in ("company", "layoff_closure"))


def amends(row: dict[str, Any]) -> bool:
    """True for a row that restates a notice (an update or amendment), not one adding to it."""
    if rescinds(row):
        return False
    kind = str(row.get("layoff_closure") or "")
    if _ADDS.search(kind):
        return False
    return bool(
        _AMENDS.search(kind)
        or _AMENDS_NAME.search(str(row.get("company") or ""))
        or _AMENDS_ADDRESS.search(str(row.get("address") or ""))
    )


def _order(row: dict[str, Any]) -> tuple[str, str, str]:
    """Oldest first: by the date the agency processed it, else filed it, then when seen."""
    return (
        row.get("processed_date") or row.get("notice_date") or "",
        row.get("first_seen") or "",
        row.get("notice_date") or "",
    )


def _latest_at(
    latest: dict[tuple[Any, ...], dict[str, Any]], row: dict[str, Any]
) -> tuple[Any, ...] | None:
    """The site an amendment is about: the same notice's, else the same place's, latest."""
    same_place = [site for site, kept in latest.items() if _place(kept) == _place(row)]
    same_notice = [s for s in same_place if latest[s].get("notice_key") == row.get("notice_key")]
    found = same_notice or same_place
    return max(found, key=lambda s: _order(latest[s])) if found else None


def _place(row: dict[str, Any]) -> tuple[Any, Any]:
    return (row.get("address"), row.get("city"))


def _later_filing(kept: dict[str, Any], row: dict[str, Any]) -> bool:
    """True when `row`, of the same notice and place, was processed on a later day.

    The stages of one notice are processed together; a row processed later is
    a further filing that restates the notice.
    """
    before, after = kept.get("processed_date"), row.get("processed_date")
    return bool(before and after and after > before)


def _withdrawn(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The rows left once rescinded notices are taken out.

    A rescission is the notice's own record retitled (Virginia, Maryland,
    New York) or a further row of it: every row of the notice it names goes,
    and it with them. One that is a notice of its own takes out the notices
    at the same place on its notice date, or else the latest one there.
    """
    rescissions = [r for r in items if rescinds(r)]
    rows = [r for r in items if not rescinds(r)]
    gone: set[Any] = set()
    for r in rescissions:
        named = {x["notice_key"] for x in rows if x.get("notice_key") == r.get("notice_key")}
        if not named:
            here = [x for x in rows if _place(x) == _place(r)]
            same_day = [x for x in here if x.get("notice_date") == r.get("notice_date")]
            earlier = [x for x in here if _order(x) <= _order(r)]
            if same_day:
                named = {x.get("notice_key") for x in same_day}
            elif earlier:
                named = {max(earlier, key=_order).get("notice_key")}
        gone |= named
    return [r for r in rows if r.get("notice_key") not in gone]


def _amended(earlier: dict[str, Any], amendment: dict[str, Any]) -> dict[str, Any]:
    """The amendment, keeping the earlier row's count or date where it gives none.

    Iowa lists a change of date with 0 workers: that is no count.
    """
    merged = dict(amendment)
    for name in ("employees", "effective_date"):
        if merged.get(name) in (None, "", 0):
            merged[name] = earlier.get(name)
    return merged


def group(
    rows: Iterable[dict[str, Any]], seen_in: Iterable[dict[str, Any]] | None = None
) -> list[Group]:
    """Rows grouped by company within each state, largest first.

    `seen_in` widens where "other states" is looked for (a longer period's
    rows, say) without adding those rows to the groups.

    Pass the rows of the period wanted (a week's new rows, say). A site that
    an agency lists again for an amendment is counted once, at its latest
    figure, so an amended notice does not double its employees. That holds
    whether the agency lists the amendment under the notice it amends
    (Massachusetts, Wisconsin: the same notice_key) or as a notice of its
    own (Iowa, the District of Columbia): a row marked as an update or an
    amendment (`amends`) takes the place of the company's latest row at the
    same site, even when it moves the layoff date, keeping that row's count
    or date where the amendment gives none. An amendment that adds workers
    ("Additional Employees") adds to the count instead. Rows that are not amendments
    and list one site with different dates are a staged layoff and add up.
    An amendment whose original falls before the period is counted in it.
    An update may be marked in the type or in the name as filed ("UPDATE
    Acme", "Acme (Updated)"). A rescinded notice (`rescinds`) counts for
    nothing, and a company left with no notices is not listed. Rows of a
    notice that its agency corrected in place and no longer lists are left
    out before this, by the store (`rows.gone`).
    """
    rows = [r for r in rows if r.get("company")]
    context = [r for r in (seen_in or []) if r.get("company")]
    merged = _merge_longer_keys(company_key(r["company"]) for r in (*rows, *context))
    members: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    states: dict[str, set[str]] = defaultdict(set)
    for row in rows:
        key, state = merged[company_key(row["company"])], str(row.get("state") or "CA")
        members[key, state].append(row)
        states[key].add(state)
    for row in context:
        states[merged[company_key(row["company"])]].add(str(row.get("state") or "CA"))

    groups: list[Group] = []
    for (key, state), items in members.items():
        latest: dict[tuple[Any, ...], dict[str, Any]] = {}
        for row in sorted(_withdrawn(items), key=_order):
            site: tuple[Any, ...] = (
                row.get("state"),
                row.get("notice_key"),
                row.get("address"),
                row.get("city"),
            )
            if amends(row):
                earlier = _latest_at(latest, row)
                if earlier is not None:
                    latest[earlier] = _amended(latest[earlier], row)
                    continue
            if site in latest and _later_filing(latest[site], row):
                # New York lists an amended notice beside the original, under
                # its date, with a later posting date: it restates the site.
                latest[site] = _amended(latest[site], row)
                continue
            if site in latest:
                kept, date = latest[site].get("effective_date"), row.get("effective_date")
                if kept and not date:
                    continue  # the same layoff listed once without its date
                if kept and date and date != kept:
                    site = (*site, date)  # staged dates at one site are separate
            latest[site] = row
        sites = list(latest.values())
        if not sites:
            continue  # every notice in it was rescinded
        counts = [r["employees"] for r in sites if r.get("employees") is not None]
        notice_dates = sorted(r["notice_date"] for r in items if r.get("notice_date"))
        effective = sorted(r["effective_date"] for r in sites if r.get("effective_date"))
        cleaned = sorted({clean_name(r["company"]) for r in items}, key=lambda n: (len(n), n))
        groups.append(
            Group(
                key=key,
                state=state,
                name=cleaned[0],
                names=sorted({r["company"] for r in items}),
                other_states=sorted(states[key] - {state}),
                notices=len({r.get("notice_key") for r in items}),
                sites=len(sites),
                employees=sum(counts) if counts else None,
                first_notice=notice_dates[0] if notice_dates else None,
                last_notice=notice_dates[-1] if notice_dates else None,
                effective_from=effective[0] if effective else None,
                effective_to=effective[-1] if effective else None,
            )
        )
    return sorted(groups, key=lambda g: (-(g.employees or 0), g.name, g.state))
