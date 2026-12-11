"""The public site: a page of recent notices, Atom feeds and the data as files.

Built from the state into a folder of static files (GitHub Pages serves it):
  index.html        the last weeks, a table per day, one line per company per state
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
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from warnbot import sources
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
<link rel="alternate" type="application/atom+xml" title="{title}" href="feed.xml">
<link rel="stylesheet" href="tokens.css">
<style>
body {{ background: var(--background); color: var(--text); font-family: var(--font-sans);
  font-size: var(--type-body-medium-size); line-height: var(--type-body-medium-line);
  margin: 0; padding: var(--space-6); }}
main {{ max-width: 110ch; margin: 0 auto; }}
h1 {{ font-size: var(--type-headline-medium-size); line-height: var(--type-headline-medium-line);
  font-weight: var(--type-headline-medium-weight); margin: 0 0 var(--space-3); }}
h2 {{ font-size: var(--type-title-medium-size); line-height: var(--type-title-medium-line);
  font-weight: var(--type-title-medium-weight); margin: var(--space-6) 0 var(--space-2); }}
p, ul {{ margin: 0 0 var(--space-3); }}
.muted {{ color: var(--text-muted); }}
a {{ color: var(--primary); }}
a:focus-visible {{ outline: 3px solid var(--primary); outline-offset: 2px; }}
.card {{ background: var(--surface); border: 1px solid var(--border);
  border-radius: var(--rounded-lg); box-shadow: var(--elevation-1); overflow-x: auto; }}
table {{ border-collapse: collapse; width: 100%; table-layout: fixed; }}
th:nth-child(1) {{ width: 40%; }}
th:nth-child(2) {{ width: 8%; }}
th:nth-child(5) {{ width: 22%; }}
td:first-child {{ overflow-wrap: anywhere; }}
th, td {{ text-align: left; padding: var(--space-2) var(--space-3);
  border-bottom: 1px solid var(--border); vertical-align: top; }}
tr:last-child td {{ border-bottom: none; }}
th {{ font-size: var(--type-label-medium-size); font-weight: var(--type-label-medium-weight);
  color: var(--text-muted); }}
.num {{ text-align: right; font-variant-numeric: tabular-nums; }}
</style>
</head>
<body>
<main>
<h1>{title}</h1>
<p>Layoff and closure notices filed under the WARN Act, read each day from the state agencies
that publish them and grouped by company within each state. {states_line}</p>
<p>Subscribe: <a href="feed.xml">all states (Atom)</a>{state_feeds}.
Data for the last {days} days: <a href="notices.json">JSON</a>, <a href="notices.csv">CSV</a>.
<a href="{repo}">Source code and method</a>.</p>
<p class="muted">Updated {updated} UTC. Figures are as the agencies published them and can
change when a notice is amended. Dates for {month_only} show the month only.</p>
{days_html}
</main>
</body>
</html>
"""


def page(rows: list[dict[str, Any]], now: dt.datetime) -> str:
    e = html.escape
    present = sorted({str(r["state"]) for r in rows})
    month_only = sorted({str(r["state"]) for r in rows if r.get("date_precision") == "month"})
    sections = []
    for day, groups in _days(rows):
        body = "".join(
            "<tr>"
            f"<td>{e(g.name)}</td><td>{e(g.state)}</td>"
            f'<td class="num">{e(_count(g.employees))}</td><td class="num">{g.sites}</td>'
            f"<td>{e(_span(g.effective_from, g.effective_to))}</td>"
            f"<td>{e(', '.join(g.other_states))}</td>"
            "</tr>"
            for g in groups
        )
        sections.append(
            f'<h2 id="d{e(day)}">{e(day)}</h2>\n<div class="card"><table>'
            "<thead><tr><th>Company</th><th>State</th>"
            '<th class="num">Employees</th><th class="num">Sites</th>'
            "<th>Effective</th><th>Also filed in</th></tr></thead>"
            f"<tbody>{body}</tbody></table></div>"
        )
    state_feeds = "".join(f', <a href="states/{e(s)}.xml">{e(s)}</a>' for s in present)
    agencies = "; ".join(
        f"{s.state}: {s.agency}" for s in sources.SOURCES.values() if s.state in present
    )
    return PAGE.format(
        title=e(TITLE),
        states_line=e(f"Sources: {agencies}.") if agencies else "",
        state_feeds=state_feeds,
        days=DAYS,
        repo=e(REPO_URL),
        updated=e(now.strftime("%Y-%m-%d %H:%M")),
        month_only=e(", ".join(month_only) or "no state"),
        days_html="\n".join(sections) or '<p class="muted">No notices in this period.</p>',
    )


def build(rows: list[dict[str, Any]], out: Path, site: str = SITE_URL) -> dict[str, int]:
    """Write the site for `rows` (store.recent_rows) into `out`; returns counts."""
    site = site.rstrip("/") + "/"
    now = dt.datetime.now(dt.UTC)
    out.mkdir(parents=True, exist_ok=True)
    (out / "states").mkdir(exist_ok=True)
    (out / "tokens.css").write_text(_TOKENS.read_text(encoding="utf-8"), encoding="utf-8")
    (out / "index.html").write_text(page(rows, now), encoding="utf-8")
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
