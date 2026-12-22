"""The map that leads the page: employees affected in each state, shaded.

Drawn when the site is built, as plain SVG from outlines made once by
ops/us_states.py, so the page needs no map library. A state starts white (no
notices) and takes a darker purple the more employees its notices affect.
States warnBot does not read are hatched, so they do not pass for states
with no layoffs.

The map shows one period at a time: the week the page leads with (the
default, the notices the weekly post lists), this calendar month, the last
six calendar months, or the calendar year so far. None reaches back past 1
January of this year. The shades' breaks are set for each period from its
own figures (five steps at most), and the legend gives them; the same
figures are in a table under the map.
"""

from __future__ import annotations

import datetime as dt
import html
import json
from collections import defaultdict
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from . import sources
from .company import Group, group

_OUTLINES = Path(__file__).parent / "site_assets" / "us-states.json"
STEPS = 5  # purple steps, lightest to darkest (--map-1 to --map-5)
# The steps in each theme, validated as an ordinal ramp against that theme's
# surface (dataviz validate_palette --ordinal). Dark runs dim to bright.
LIGHT = ("#bda7e6", "#a183d4", "#865fc1", "#6a3ea5", "#4e2281")
DARK = ("#6e519d", "#8d6cc2", "#ab8be3", "#c8aefa", "#e4d6ff")


@cache
def outlines() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(_OUTLINES.read_text(encoding="utf-8"))
    return data


@dataclass
class Window:
    """One period the map can show."""

    key: str
    label: str  # the button
    span: str  # what it covers, in words
    rows: list[dict[str, Any]]


@dataclass
class Figures:
    employees: int = 0  # the known counts, added up
    companies: int = 0
    unstated: int = 0  # companies that gave no count


def _day(day: dt.date) -> str:
    return f"{day.day} {day:%B %Y}"


def windows(
    today: dt.date,
    rows: list[dict[str, Any]],
    week: tuple[str, str, list[dict[str, Any]]] | None = None,
) -> list[Window]:
    """The periods the map offers, the first shown by default.

    `rows` are store.recent_rows from 1 January (each with its `listed` day);
    `week` is (label, span, rows) of the week the page leads with.
    """
    year = dt.date(today.year, 1, 1)
    month = today.replace(day=1)
    half = month.replace(month=max(1, month.month - 5))  # six months, this one included
    found = []
    if week is not None:
        label, span, week_rows = week
        found.append(Window("week", label, span, week_rows))

    def since(start: dt.date) -> list[dict[str, Any]]:
        first, last = start.isoformat(), today.isoformat()
        return [r for r in rows if first <= str(r.get("listed") or "") <= last]

    found += [
        Window("month", "1 month", f"{_day(month)} to {_day(today)}", since(month)),
        Window("half", "6 months", f"{_day(half)} to {_day(today)}", since(half)),
        Window("year", "12 months", f"{_day(year)} to {_day(today)}", since(year)),
    ]
    return found


def figures(rows: list[dict[str, Any]]) -> dict[str, Figures]:
    """Each state's employees and companies, counted as the rest of the page counts them."""
    return tally(group(rows))


def tally(groups: list[Group]) -> dict[str, Figures]:
    """Each state's employees and companies, from company.group() of a period's rows."""
    found: dict[str, Figures] = defaultdict(Figures)
    for g in groups:
        f = found[g.state]
        f.companies += 1
        if g.employees is None:
            f.unstated += 1
        else:
            f.employees += g.employees
    return dict(found)


def _nice(value: int) -> int:
    """The largest of 1, 2, 5, 10, 20, 50, ... at or below `value` (at least 1)."""
    best, step = 1, 1
    while step <= value:
        best = max(n for n in (step, 2 * step, 5 * step) if n <= value)
        step *= 10
    return best


def breaks(values: list[int]) -> list[int]:
    """The lowest figure of each shade: [1, ...], at most STEPS, from the largest figure.

    Counts run from a handful to thousands, so the steps grow by one ratio,
    from 1 to the largest figure, each rounded down to 1, 2 or 5 of a power
    of ten so the legend reads easily ([1, 5, 50, 200, 2000] for a largest
    of 20,000); repeats collapse into fewer shades.
    """
    top = max((v for v in values if v > 0), default=0)
    if not top:
        return []
    cuts = [_nice(int(top ** (i / STEPS))) for i in range(1, STEPS)]
    return sorted({1, *(c for c in cuts if c > 1)})


def shade(value: int, bounds: list[int]) -> int:
    """The purple step (1 to STEPS) for `value`; 0 for none.

    With fewer shades than steps, they are spread over the whole ramp.
    """
    if value <= 0 or not bounds:
        return 0
    index = max(i for i, b in enumerate(bounds) if b <= value)
    if len(bounds) == 1:
        return STEPS
    return 1 + round(index * (STEPS - 1) / (len(bounds) - 1))


def ranges(bounds: list[int]) -> list[str]:
    found = []
    for low, high in zip(bounds, [*bounds[1:], None][: len(bounds)], strict=True):
        if high is None:
            found.append(f"{low:,} or more")
        elif high - 1 == low:
            found.append(f"{low:,}")
        else:
            found.append(f"{low:,} to {high - 1:,}")
    return found


def value(f: Figures | None) -> int:
    """What a state is shaded by: its known count; 1 when its companies gave none."""
    if f is None:
        return 0
    return f.employees or (1 if f.companies else 0)


def _tip(name: str, f: Figures | None, read: bool) -> str:
    if not read:
        return f"{name}: not read by warnBot"
    if f is None:
        return f"{name}: no notices"
    companies = f"{f.companies:,} {'company' if f.companies == 1 else 'companies'}"
    if f.employees == 0:
        return f"{name}: {companies}, no count given"
    extra = f" ({f.unstated:,} gave no count)" if f.unstated else ""
    return f"{name}: {f.employees:,} employees, {companies}{extra}"


def html_section(found: list[Window], have: set[str] | None = None) -> str:
    """The map, its period buttons, legend and table, for the page.

    `have` is the states warnBot holds notices for; the others are shown as
    not read, as is a state with a source that has never answered
    (Mississippi's site went offline before its first run).
    """
    e = html.escape
    shapes = outlines()
    states: dict[str, dict[str, str]] = shapes["states"]
    read = {s for s in sources.SOURCES if s in states and (have is None or s in have)}
    per = {w.key: figures(w.rows) for w in found}
    bounds = {w.key: breaks([value(f) for f in per[w.key].values()]) for w in found}
    first = found[0].key

    paths = []
    tips: dict[str, dict[str, str]] = {w.key: {} for w in found}
    for code, shape in states.items():
        marks = {}
        for w in found:
            f = per[w.key].get(code)
            mark = str(shade(value(f), bounds[w.key])) if code in read else "x"
            marks[w.key] = mark
            tips[w.key][code] = _tip(shape["name"], f, code in read)
        attrs = "".join(f' data-{k}="{v}"' for k, v in marks.items())
        paths.append(
            f'<path d="{shape["d"]}" data-state="{code}" data-c="{marks[first]}"{attrs}>'
            f"<title>{e(tips[first][code])}</title></path>"
        )

    def legend(w: Window) -> str:
        items = "".join(
            f'<li><span class="swatch" data-c="{shade(b, bounds[w.key])}"></span>{e(r)}</li>'
            for b, r in zip(bounds[w.key], ranges(bounds[w.key]), strict=True)
        )
        hidden = "" if w.key == first else " hidden"
        return (
            f'<div class="map-key" data-window="{w.key}"{hidden}>'
            f'<p class="muted">{e(w.span)}. Employees affected:</p>'
            f'<ul class="legend"><li><span class="swatch" data-c="0"></span>None</li>{items}'
            '<li><span class="swatch" data-c="x"></span>Not read</li></ul></div>'
        )

    buttons = "".join(
        f'<input type="radio" name="map-window" id="mw-{w.key}" value="{w.key}"'
        f'{" checked" if w.key == first else ""}><label for="mw-{w.key}">{e(w.label)}</label>'
        for w in found
    )
    head = "".join(f'<th scope="col" class="num">{e(w.label)}</th>' for w in found)
    body = "".join(
        f"<tr><td>{e(states[code]['name'])}</td>"
        + "".join(f'<td class="num">{_count_cell(per[w.key].get(code))}</td>' for w in found)
        + "</tr>"
        for code in sorted(read, key=lambda c: states[c]["name"])
    )
    return (
        '<section aria-labelledby="map"><h2 id="map">Employees affected, by state</h2>'
        f'<fieldset class="windows" hidden><legend class="sr-only">Period</legend>{buttons}'
        "</fieldset>"
        '<div class="map-wrap">'
        f'<svg id="usmap" viewBox="{e(shapes["viewBox"])}" role="img"'
        ' aria-label="Map of the United States shaded by employees affected in each state;'
        ' the figures are in the table below it">'
        '<defs><pattern id="unread" width="6" height="6" patternUnits="userSpaceOnUse"'
        ' patternTransform="rotate(45)"><rect class="unread-bg" width="6" height="6"/>'
        '<line class="unread-line" x1="0" y1="0" x2="0" y2="6"/></pattern></defs>'
        f"{''.join(paths)}</svg>"
        '<div class="map-tip" role="status" hidden></div></div>'
        + "".join(legend(w) for w in found)
        + "<details><summary>The map's figures as a table</summary>"
        '<div class="card narrow"><table><caption class="sr-only">Employees affected by state'
        " in each period</caption>"
        f'<thead><tr><th scope="col">State</th>{head}</tr></thead><tbody>{body}</tbody>'
        "</table></div>"
        f'<p class="muted">Not read: {e(", ".join(sorted(set(states) - read)))}.</p></details>'
        f'<script type="application/json" id="map-tips">{_json(tips)}</script>'
        f"<script>{_SCRIPT}</script></section>"
    )


def _count_cell(f: Figures | None) -> str:
    if f is None:
        return "0"
    if f.employees == 0 and f.companies:
        return "?"
    return f"{f.employees:,}"


def _json(value: Any) -> str:
    """JSON safe inside a <script> element."""
    return json.dumps(value, separators=(",", ":")).replace("</", "<\\/")


# Switches the period, and shows a state's figures on hover or tap. Without
# scripts the map shows its first period and the buttons stay hidden.
_SCRIPT = """
(() => {
  const map = document.getElementById("usmap");
  const tips = JSON.parse(document.getElementById("map-tips").textContent);
  const tip = document.querySelector(".map-tip");
  const tools = document.querySelector(".windows");
  let current = tools.querySelector("input:checked").value;
  const show = (key) => {
    current = key;
    for (const p of map.querySelectorAll("path")) {
      p.dataset.c = p.dataset[key];
      p.querySelector("title").textContent = tips[key][p.dataset.state];
    }
    for (const k of document.querySelectorAll(".map-key")) k.hidden = k.dataset.window !== key;
    tip.hidden = true;
  };
  tools.hidden = false;
  tools.addEventListener("change", (ev) => show(ev.target.value));
  const place = (ev) => {
    const p = ev.target.closest("path");
    if (!p) { tip.hidden = true; return; }
    const box = map.parentElement.getBoundingClientRect();
    tip.textContent = tips[current][p.dataset.state];
    tip.hidden = false;
    const x = Math.min(ev.clientX - box.left + 12, box.width - tip.offsetWidth);
    tip.style.left = Math.max(0, x) + "px";
    let y = ev.clientY - box.top + 12;
    if (y + tip.offsetHeight > box.height) y = ev.clientY - box.top - tip.offsetHeight - 12;
    tip.style.top = Math.max(0, y) + "px";
  };
  map.addEventListener("pointermove", place);
  map.addEventListener("pointerdown", place);
  map.addEventListener("pointerleave", () => { tip.hidden = true; });
})();
"""
