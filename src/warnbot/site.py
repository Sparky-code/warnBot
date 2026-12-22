"""The public site: a page of recent notices, Atom feeds and the data as files.

Built from the state into a folder of static files (GitHub Pages serves it):
  index.html        the week at a glance (the same notices as the weekly post),
                    then the last weeks, a table per day, one line per company per state
  feed.xml          Atom, every state, one entry per company per state per day
  states/XX.xml     the same for one state
  notices.json/csv  the rows behind them

Everything shown comes from agencies' filings, so every value is escaped on
its way into HTML or XML. Rows carry no contact details (the sources leave
them out), and none are added here.
"""

from __future__ import annotations

import csv
import datetime as dt
import html
import io
import json
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from warnbot import sources, usmap
from warnbot.company import Group, group

DAYS = 60  # how far back the page, the feeds and the files go
SITE_URL = "https://sparky-code.github.io/warnBot/"
REPO_URL = "https://github.com/Sparky-code/warnBot"
TITLE = "WARN layoff notices"
ATOM = "http://www.w3.org/2005/Atom"
DATA_FIELDS = (
    "listed",
    "state",
    "company",
    "notice_date",
    "date_precision",
    "processed_date",
    "effective_date",
    "employees",
    "layoff_closure",
    "city",
    "county",
    "region",
    "address",
    "industry",
)
_TOKENS = Path(__file__).parent / "site_assets" / "tokens.css"
TOP = 10  # largest layoffs listed for the week, as in the weekly post


@dataclass
class Week:
    """The week the page leads with: notices first seen in [start, end)."""

    start: dt.date
    end: dt.date  # exclusive
    rows: list[dict[str, Any]]
    complete: bool = True
    previous: list[dict[str, Any]] | None = None  # the week before, when it can be compared
    context: list[dict[str, Any]] = field(default_factory=list)  # for "also in"
    joined: list[str] = field(default_factory=list)  # states first read during the week


def _date(day: dt.date) -> str:
    return f"{day.day} {day:%B %Y}"


def _heading_day(day: str) -> str:
    """2026-12-11 as "Friday, 11 December 2026"."""
    try:
        when = dt.date.fromisoformat(day)
    except ValueError:
        return day
    return f"{when:%A}, {_date(when)}"


def _compact(value: int) -> str:
    """1,284 as is; 12,900 as 12.9K, as a figure in a tile."""
    if value < 10_000:
        return f"{value:,}"
    if value < 1_000_000:
        return f"{value / 1_000:.1f}".rstrip("0").rstrip(".") + "K"
    return f"{value / 1_000_000:.1f}".rstrip("0").rstrip(".") + "M"


def _days(rows: list[dict[str, Any]]) -> list[tuple[str, list[Group]]]:
    """(day, that day's groups), newest day first."""
    by_day: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_day[row["listed"]].append(row)
    return [(day, group(by_day[day], seen_in=rows)) for day in sorted(by_day, reverse=True)]


def _count(value: int | None) -> str:
    return f"{value:,}" if value is not None else "not stated"


def _span(first: str | None, last: str | None) -> str:
    if not first:
        return ""
    return first if first == last or not last else f"{first} to {last}"


def summary(g: Group) -> str:
    """One group in a sentence or two, for a feed entry."""
    sites = "1 site" if g.sites == 1 else f"{g.sites} sites"
    parts = [f"{_count(g.employees)} employees at {sites} in {g.state}."]
    if g.first_notice:
        parts.append(f"Notice dated {_span(g.first_notice, g.last_notice)}.")
    if g.effective_from:
        parts.append(f"Effective {_span(g.effective_from, g.effective_to)}.")
    if g.other_states:
        parts.append(f"Also filed in {', '.join(g.other_states)} in the last {DAYS} days.")
    if len(g.names) > 1:
        parts.append(f"Filed under {len(g.names)} names, including: {'; '.join(g.names[:3])}.")
    elif g.names and g.names[0] != g.name:
        parts.append(f"Filed as: {g.names[0]}.")
    return " ".join(parts)


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "unnamed"


def feed(rows: list[dict[str, Any]], site: str, state: str | None, now: dt.datetime) -> bytes:
    """An Atom feed of `rows`, for one state or (state=None) for all."""
    ET.register_namespace("", ATOM)
    path = f"states/{state}.xml" if state else "feed.xml"
    root = ET.Element(f"{{{ATOM}}}feed")

    def add(parent: ET.Element, tag: str, text: str | None = None, **attrs: str) -> ET.Element:
        node = ET.SubElement(parent, f"{{{ATOM}}}{tag}", attrs)
        node.text = text
        return node

    add(root, "title", f"{TITLE}: {state}" if state else TITLE)
    add(root, "id", site + path)
    add(root, "link", href=site + path, rel="self", type="application/atom+xml")
    add(root, "link", href=site, rel="alternate", type="text/html")
    add(root, "updated", now.strftime("%Y-%m-%dT%H:%M:%SZ"))
    add(add(root, "author"), "name", "warnBot")
    for day, groups in _days(rows):
        for g in groups:
            entry = add(root, "entry")
            add(entry, "title", f"{g.name} ({g.state}): {_count(g.employees)} employees")
            add(entry, "id", f"tag:warnbot,2026:{g.state}/{_slug(g.key)}/{day}")
            add(entry, "updated", f"{day}T12:00:00Z")
            add(entry, "link", href=f"{site}#d{day}", rel="alternate", type="text/html")
            source = sources.SOURCES.get(g.state)
            if source:
                add(entry, "link", href=source.page, rel="via", title=source.agency)
            add(entry, "category", term=g.state)
            add(entry, "summary", summary(g))
    document: bytes = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    return document


PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<meta name="description" content="Layoff and closure notices filed under the WARN Act,
read daily from state agencies: the week at a glance, every notice by day, and feeds.">
<link rel="alternate" type="application/atom+xml" title="{title}" href="feed.xml">
<link rel="stylesheet" href="tokens.css">
<style>
body {{ background: var(--background); color: var(--text); font-family: var(--font-sans);
  font-size: var(--type-body-medium-size); line-height: var(--type-body-medium-line);
  margin: 0; padding: var(--space-6); }}
main, footer {{ max-width: 110ch; margin: 0 auto; }}
h1 {{ font-size: var(--type-headline-medium-size); line-height: var(--type-headline-medium-line);
  font-weight: var(--type-headline-medium-weight); margin: 0 0 var(--space-2); }}
h2 {{ font-size: var(--type-title-large-size); line-height: var(--type-title-large-line);
  font-weight: var(--type-title-large-weight); margin: var(--space-7) 0 var(--space-2); }}
h3 {{ font-size: var(--type-title-medium-size); line-height: var(--type-title-medium-line);
  font-weight: var(--type-title-medium-weight); margin: var(--space-5) 0 var(--space-2); }}
p, ul {{ margin: 0 0 var(--space-3); }}
.muted {{ color: var(--text-muted); }}
a {{ color: var(--primary); }}
a:focus-visible, summary:focus-visible {{ outline: 3px solid var(--primary); outline-offset: 2px; }}
.sr-only {{ position: absolute; width: 1px; height: 1px; overflow: hidden;
  clip: rect(0 0 0 0); white-space: nowrap; }}
.card {{ background: var(--surface); border: 1px solid var(--border);
  border-radius: var(--rounded-lg); box-shadow: var(--elevation-1); overflow-x: auto; }}
.card.narrow {{ max-width: 28rem; }}
table {{ border-collapse: collapse; width: 100%; }}
table.notices {{ table-layout: fixed; min-width: 40rem; }}
th, td {{ box-sizing: border-box; }}
.notices th:nth-child(1) {{ width: 36%; }}
.notices th:nth-child(2) {{ width: 8%; }}
.notices th:nth-child(3) {{ width: 13%; }}
.notices th:nth-child(4) {{ width: 8%; }}
.notices th:nth-child(5) {{ width: 22%; }}
.notices th:nth-child(6) {{ width: 13%; }}
.notices td:first-child {{ overflow-wrap: anywhere; }}
th, td {{ text-align: left; padding: var(--space-2) var(--space-3);
  border-bottom: 1px solid var(--border); vertical-align: top; }}
tr:last-child td {{ border-bottom: none; }}
th {{ font-size: var(--type-label-medium-size); font-weight: var(--type-label-medium-weight);
  color: var(--text-muted); }}
.num {{ text-align: right; font-variant-numeric: tabular-nums; }}
.tiles {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(12rem, 1fr));
  gap: var(--space-3); margin: var(--space-4) 0; }}
.tile {{ background: var(--surface); border: 1px solid var(--border);
  border-radius: var(--rounded-lg); box-shadow: var(--elevation-1); padding: var(--space-4); }}
.tile p {{ margin: 0; }}
.tile-label {{ font-size: var(--type-label-large-size); line-height: var(--type-label-large-line);
  font-weight: var(--type-label-large-weight); color: var(--text-muted); }}
.tile-value {{ font-size: var(--type-headline-large-size);
  line-height: var(--type-headline-large-line); font-weight: 600;
  margin: var(--space-1) 0 0; }}
.tile-note {{ color: var(--text-muted); margin-top: var(--space-1); }}
footer {{ border-top: 1px solid var(--border); margin-top: var(--space-8);
  padding-top: var(--space-5); color: var(--text-muted); }}
footer ul {{ padding-left: var(--space-5); }}
summary {{ cursor: pointer; color: var(--text); margin-bottom: var(--space-2); }}
/* The map's purple steps, lightest to darkest: validated as an ordinal ramp
   against the surface in each mode (dataviz validate_palette --ordinal). */
:root {{ --map-1: #bda7e6; --map-2: #a183d4; --map-3: #865fc1; --map-4: #6a3ea5;
  --map-5: #4e2281; }}
@media (prefers-color-scheme: dark) {{ :root:not([data-theme="light"]) {{
  --map-1: #6e519d; --map-2: #8d6cc2; --map-3: #ab8be3; --map-4: #c8aefa; --map-5: #e4d6ff; }} }}
:root[data-theme="dark"] {{ --map-1: #6e519d; --map-2: #8d6cc2; --map-3: #ab8be3;
  --map-4: #c8aefa; --map-5: #e4d6ff; }}
.windows {{ display: inline-flex; flex-wrap: wrap; gap: var(--space-1); margin: 0 0 var(--space-3);
  padding: var(--space-1); border: 1px solid var(--border); border-radius: var(--rounded-full); }}
.windows[hidden] {{ display: none; }}
.windows input {{ position: absolute; opacity: 0; width: 1px; height: 1px; }}
.windows label {{ padding: var(--space-1) var(--space-3); border-radius: var(--rounded-full);
  cursor: pointer; font-size: var(--type-label-large-size);
  font-weight: var(--type-label-large-weight); }}
.windows input:checked + label {{ background: var(--primary); color: var(--on-primary); }}
.windows input:focus-visible + label {{ outline: 3px solid var(--primary); outline-offset: 2px; }}
.map-wrap {{ position: relative; max-width: 60rem; overflow: hidden; }}
#usmap {{ display: block; width: 100%; height: auto; }}
#usmap path {{ fill: var(--surface); stroke: var(--text-muted); stroke-width: 0.75;
  stroke-linejoin: round; }}
#usmap path:hover {{ stroke: var(--text); stroke-width: 2; }}
.swatch[data-c="1"] {{ background: var(--map-1); }}
.swatch[data-c="2"] {{ background: var(--map-2); }}
.swatch[data-c="3"] {{ background: var(--map-3); }}
.swatch[data-c="4"] {{ background: var(--map-4); }}
.swatch[data-c="5"] {{ background: var(--map-5); }}
#usmap path[data-c="1"] {{ fill: var(--map-1); }}
#usmap path[data-c="2"] {{ fill: var(--map-2); }}
#usmap path[data-c="3"] {{ fill: var(--map-3); }}
#usmap path[data-c="4"] {{ fill: var(--map-4); }}
#usmap path[data-c="5"] {{ fill: var(--map-5); }}
#usmap path[data-c="x"] {{ fill: url(#unread); }}
.unread-bg {{ fill: var(--surface-variant); }}
.unread-line {{ stroke: var(--text-muted); stroke-opacity: 0.45; stroke-width: 1.5; }}
.swatch {{ display: inline-block; width: var(--space-5); height: var(--space-3);
  margin-right: var(--space-2); vertical-align: middle; background: var(--surface);
  border: 1px solid var(--text-muted); border-radius: var(--rounded-sm); }}
.swatch[data-c="x"] {{ background: repeating-linear-gradient(45deg, var(--surface-variant) 0 3px,
  var(--border) 3px 5px); }}
.legend {{ display: flex; flex-wrap: wrap; gap: var(--space-2) var(--space-4); list-style: none;
  padding: 0; margin: 0 0 var(--space-3); }}
.map-key p {{ margin: var(--space-2) 0 var(--space-1); }}
.map-tip {{ position: absolute; pointer-events: none; background: var(--surface);
  border: 1px solid var(--border); border-radius: var(--rounded-md); box-shadow: var(--elevation-3);
  padding: var(--space-2) var(--space-3); max-width: min(20rem, 80%); }}
@media (max-width: 40rem) {{
  body {{ padding: var(--space-4); }}
}}
</style>
</head>
<body>
<main>
<h1>{title}</h1>
<p>Layoff and closure notices filed under the WARN Act, read each day from the state agencies
that publish them, grouped by company within each state.</p>
<p><a href="feed.xml">Subscribe (Atom)</a> · Data:
<a href="notices.json">JSON</a>, <a href="notices.csv">CSV</a> ·
<a href="#days">Every notice, by day</a></p>
{map_html}
{week_html}
<section aria-labelledby="days">
<h2 id="days">Every notice of the last {days} days, by day</h2>
{days_html}
</section>
</main>
<footer>
<p>Updated {updated} UTC. Figures are as the agencies published them and can change when a
notice is amended. Dates for {month_only} show the month only.</p>
<p>Feeds by state: <a href="feed.xml">all states</a>{state_feeds}.
<a href="{repo}">Source code and method</a>.</p>
<details><summary>Sources: {states} state agencies</summary><ul>{agencies}</ul></details>
</footer>
</body>
</html>
"""


def _table(groups: list[Group], caption: str) -> str:
    e = html.escape
    body = "".join(
        "<tr>"
        f"<td>{e(g.name)}</td><td>{e(g.state)}</td>"
        f'<td class="num">{e(_count(g.employees))}</td><td class="num">{g.sites}</td>'
        f"<td>{e(_span(g.effective_from, g.effective_to))}</td>"
        f"<td>{e(', '.join(g.other_states))}</td>"
        "</tr>"
        for g in groups
    )
    return (
        '<div class="card"><table class="notices">'
        f'<caption class="sr-only">{e(caption)}</caption>'
        '<thead><tr><th scope="col">Company</th><th scope="col">State</th>'
        '<th scope="col" class="num">Employees</th><th scope="col" class="num">Sites</th>'
        '<th scope="col">Effective</th><th scope="col">Also in</th></tr></thead>'
        f"<tbody>{body}</tbody></table></div>"
    )


def _known(groups: list[Group]) -> int:
    return sum(g.employees for g in groups if g.employees is not None)


def _tile(label: str, value: str, note: str = "") -> str:
    e = html.escape
    extra = f'<p class="tile-note">{e(note)}</p>' if note else ""
    return (
        f'<div class="tile"><p class="tile-label">{e(label)}</p>'
        f'<p class="tile-value">{e(value)}</p>{extra}</div>'
    )


def week_html(week: Week) -> str:
    """The week at a glance: headline figures, the largest layoffs, and each state."""
    e = html.escape
    groups = group(week.rows, seen_in=week.context or week.rows)
    last_day = week.end - dt.timedelta(days=1)
    if week.complete:
        heading = f"Week of {_date(week.start)}"
        span = f"Monday {_date(week.start)} to Sunday {_date(last_day)}"
    else:
        heading = "This week so far"
        span = f"Monday {_date(week.start)} to {last_day:%A} {_date(last_day)}"
    intro = (
        f'<p class="muted">Notices first published from {e(span)}, grouped by company'
        " within each state: the notices the weekly post lists.</p>"
    )
    if week.joined:
        names = ", ".join(week.joined)
        intro += (
            f'<p class="muted">warnBot started reading {e(names)} during this week. What those'
            " states already listed then is in the daily list below but not in these"
            " figures; their new notices count from then on.</p>"
        )
    if not groups:
        return (
            f'<section aria-labelledby="week"><h2 id="week">{e(heading)}</h2>{intro}'
            "<p>No new notices this week.</p></section>"
        )

    states = sorted({g.state for g in groups})
    unstated = sum(1 for g in groups if g.employees is None)
    note = ""
    if week.previous is not None:
        earlier = group(week.previous, seen_in=week.context or week.previous)
        note = f"{_known(earlier):,} the week before"
    elif unstated:
        note = f"{unstated} {'company' if unstated == 1 else 'companies'} gave no count"
    tiles = (
        _tile("Employees affected", _compact(_known(groups)), note)
        + _tile("Companies", f"{len(groups):,}")
        + _tile("States", f"{len(states)}", ", ".join(states))
    )

    by_state: dict[str, list[Group]] = defaultdict(list)
    for g in groups:
        by_state[g.state].append(g)
    order = sorted(by_state, key=lambda st: (-_known(by_state[st]), st))
    state_rows = "".join(
        f'<tr><td>{e(st)}</td><td class="num">{len(by_state[st]):,}</td>'
        f'<td class="num">{_known(by_state[st]):,}</td></tr>'
        for st in order
    )
    more = len(groups) - TOP
    top = min(TOP, len(groups))
    return (
        f'<section aria-labelledby="week"><h2 id="week">{e(heading)}</h2>{intro}'
        f'<div class="tiles">{tiles}</div>'
        "<h3>Largest layoffs</h3>"
        + _table(groups[:TOP], f"The {top} largest layoffs of the week")
        + (f'<p class="muted">And {more} more below, by day.</p>' if more > 0 else "")
        + '<h3>By state</h3><div class="card narrow"><table>'
        '<caption class="sr-only">Companies and employees by state this week</caption>'
        '<thead><tr><th scope="col">State</th><th scope="col" class="num">Companies</th>'
        '<th scope="col" class="num">Employees</th></tr></thead>'
        f"<tbody>{state_rows}</tbody></table></div></section>"
    )


def page(
    rows: list[dict[str, Any]],
    now: dt.datetime,
    week: Week | None = None,
    periods: list[usmap.Window] | None = None,
    have: set[str] | None = None,
) -> str:
    e = html.escape
    present = sorted({str(r["state"]) for r in rows})
    month_only = sorted({str(r["state"]) for r in rows if r.get("date_precision") == "month"})
    sections = [
        f'<h3 id="d{e(day)}">{e(_heading_day(day))}</h3>\n'
        + _table(groups, f"Notices listed on {day}")
        for day, groups in _days(rows)
    ]
    state_feeds = "".join(f', <a href="states/{e(s)}.xml">{e(s)}</a>' for s in present)
    agencies = "".join(
        f'<li>{e(s.state)}: <a href="{e(s.page)}">{e(s.agency)}</a></li>'
        for s in sources.SOURCES.values()
        if s.state in present
    )
    return PAGE.format(
        title=e(TITLE),
        week_html=week_html(week) if week else "",
        map_html=usmap.html_section(periods, have) if periods else "",
        state_feeds=state_feeds,
        states=len(present),
        days=DAYS,
        repo=e(REPO_URL),
        updated=e(now.strftime("%Y-%m-%d %H:%M")),
        month_only=e(", ".join(month_only) or "no state"),
        agencies=agencies,
        days_html="\n".join(sections) or '<p class="muted">No notices in this period.</p>',
    )


def build(
    rows: list[dict[str, Any]],
    out: Path,
    site: str = SITE_URL,
    week: Week | None = None,
    periods: list[usmap.Window] | None = None,
    have: set[str] | None = None,
) -> dict[str, int]:
    """Write the site for `rows` (store.recent_rows) into `out`; returns counts.

    `week`, when given, leads the page (see Week); `periods`, when given, are
    the map's (usmap.windows), above it; `have`, the states the store holds.
    """
    site = site.rstrip("/") + "/"
    now = dt.datetime.now(dt.UTC)
    out.mkdir(parents=True, exist_ok=True)
    (out / "states").mkdir(exist_ok=True)
    (out / "tokens.css").write_text(_TOKENS.read_text(encoding="utf-8"), encoding="utf-8")
    (out / "index.html").write_text(page(rows, now, week, periods, have), encoding="utf-8")
    (out / "feed.xml").write_bytes(feed(rows, site, None, now))
    states = sorted({str(r["state"]) for r in rows})
    for state in states:
        mine = [r for r in rows if r["state"] == state]
        (out / "states" / f"{state}.xml").write_bytes(feed(mine, site, state, now))
    data = [{f: r.get(f) for f in DATA_FIELDS} for r in rows]
    (out / "notices.json").write_text(json.dumps(data, indent=1), encoding="utf-8")
    table = io.StringIO()
    writer = csv.DictWriter(table, DATA_FIELDS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(data)
    (out / "notices.csv").write_text(table.getvalue(), encoding="utf-8")
    return {"rows": len(rows), "states": len(states), "days": len({r["listed"] for r in rows})}
