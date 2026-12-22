from __future__ import annotations

import datetime as dt
import json
import re
from typing import Any

import pytest

from warnbot import usmap


def row(state: str, company: str, employees: int | None, listed: str) -> dict[str, Any]:
    return {
        "state": state,
        "company": company,
        "employees": employees,
        "notice_key": f"{state}{company}{listed}",
        "notice_date": listed,
        "listed": listed,
    }


def test_every_state_and_dc_has_an_outline() -> None:
    states = usmap.outlines()["states"]
    assert len(states) == 51
    assert states["CA"]["name"] == "California"
    assert states["DC"]["d"].startswith("M")


@pytest.mark.parametrize(
    ("today", "half"),
    [
        (dt.date(2026, 12, 22), dt.date(2026, 7, 1)),  # six months, this one included
        (dt.date(2026, 6, 3), dt.date(2026, 1, 1)),
        (dt.date(2026, 3, 9), dt.date(2026, 1, 1)),  # never before 1 January
    ],
)
def test_the_periods_stay_within_the_calendar_year(today: dt.date, half: dt.date) -> None:
    rows = [
        row("CA", "Old", 5, f"{today.year - 1}-12-31"),
        row("CA", "Half", 7, half.isoformat()),
        row("CA", "Now", 9, today.isoformat()),
    ]
    week, month, six, year = usmap.windows(today, rows, ("Last week", "a span", rows[2:]))
    assert [w.key for w in (week, month, six, year)] == ["week", "month", "half", "year"]
    assert six.span.startswith(f"{half.day} {half:%B %Y}")
    assert {r["company"] for r in six.rows} == {"Half", "Now"}
    assert {r["company"] for r in year.rows} == {"Half", "Now"}  # not last year's
    assert [r["company"] for r in week.rows] == ["Now"]


def test_in_january_every_period_but_the_week_is_this_january() -> None:
    today = dt.date(2027, 1, 6)
    rows = [row("CA", "Old", 5, "2026-12-30"), row("CA", "New", 9, "2027-01-05")]
    month, six, year = usmap.windows(today, rows)
    assert [r["company"] for r in month.rows] == [r["company"] for r in year.rows] == ["New"]
    assert six.rows == year.rows


def test_a_state_counts_as_the_page_counts_it() -> None:
    rows = [
        row("CA", "Acme", 40, "2026-12-01"),
        row("CA", "Acme - Fresno", 10, "2026-12-02"),  # one company, two notices
        row("CA", "Globex", None, "2026-12-03"),
    ]
    figures = usmap.figures(rows)
    ca = figures["CA"]
    assert (ca.employees, ca.companies, ca.unstated) == (50, 2, 1)
    assert set(figures) == {"CA"}


def test_the_steps_grow_by_one_ratio_and_read_easily() -> None:
    assert usmap.breaks([]) == []
    assert usmap.breaks([0, 0]) == []
    assert usmap.breaks([20000, 3]) == [1, 5, 50, 200, 2000]
    assert usmap.breaks([900]) == [1, 2, 10, 50, 200]
    bounds = [1, 5, 50, 200, 2000]
    assert [usmap.shade(v, bounds) for v in (0, 1, 4, 5, 199, 200, 50000)] == [0, 1, 1, 2, 3, 4, 5]
    # fewer shades are spread over the whole ramp
    assert [usmap.shade(v, [1, 2]) for v in (1, 2)] == [1, 5]


def section(have: set[str] | None = None) -> str:
    today = dt.date(2026, 12, 22)
    rows = [row("CA", "Acme", 2000, "2026-12-10"), row("TX", "Globex", None, "2026-08-01")]
    week = ("Last week", "14 to 20 December 2026", rows[:1])
    return usmap.html_section(usmap.windows(today, rows, week), have)


def shades(page: str, key: str) -> dict[str, str]:
    return dict(re.findall(rf'data-state="(\w\w)"[^>]*data-{key}="(\w)"', page))


def test_the_map_shades_each_state_for_each_period() -> None:
    page = section({"CA", "TX"})
    week, year = shades(page, "week"), shades(page, "year")
    assert (week["CA"], week["TX"], week["NV"]) == ("5", "0", "x")  # NV has no source
    assert (year["CA"], year["TX"]) == ("5", "1")  # TX gave no count: the lowest shade
    # without scripts it shows the first period
    assert re.search(r'data-state="CA" data-c="5"', page)
    assert 'id="mw-week" value="week" checked' in page
    tips = json.loads(re.search(r'id="map-tips">(.*?)</script>', page).group(1))  # type: ignore[union-attr]
    assert tips["week"]["CA"] == "California: 2,000 employees, 1 company"
    assert tips["year"]["TX"] == "Texas: 1 company, no count given"
    assert tips["week"]["TX"] == "Texas: no notices"
    assert tips["week"]["NV"] == "Nevada: not read by warnBot"


def test_a_state_with_a_source_but_no_notices_yet_is_not_read() -> None:
    # Mississippi's site went offline before its first run
    assert shades(section({"CA", "TX"}), "year")["MS"] == "x"
    assert shades(section(None), "year")["MS"] == "0"


def test_the_legend_and_table_give_the_figures() -> None:
    page = section({"CA", "TX"})
    assert "14 to 20 December 2026. Employees affected:" in page
    assert "200 or more" in page
    assert '<td>California</td><td class="num">2,000</td>' in page
    assert '<td>Texas</td><td class="num">0</td><td class="num">0</td><td class="num">?' in page
