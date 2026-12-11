from __future__ import annotations

import datetime as dt

from warnbot.company import group
from warnbot.weekly import MAX_LENGTH, format_week, length, week_key, week_of

SITE = "https://example.org/warn/"


def rows(count: int) -> list[dict[str, object]]:
    return [
        {
            "state": ("CA", "TX", "NY")[i % 3],
            "company": f"Very Long Company Name Number {i} Holdings International, Inc.",
            "notice_date": "2026-12-01",
            "employees": 1000 - i,
            "notice_key": str(i),
            "address": str(i),
        }
        for i in range(count)
    ]


def test_the_last_complete_week() -> None:
    start, end = week_of(dt.date(2026, 12, 11))  # a Friday
    assert (start, end) == (dt.date(2026, 11, 30), dt.date(2026, 12, 7))
    assert week_of(dt.date(2026, 12, 7))[0] == dt.date(2026, 11, 30)  # a Monday
    assert week_key(start) == "weekly:2026-W49"


def test_the_post_lists_the_ten_largest_and_points_to_the_rest() -> None:
    text = format_week(group(rows(14)), dt.date(2026, 11, 30), SITE)
    assert text.startswith("WARN layoff notices, week of Nov 30: 14 companies in 3 states,")
    assert "\n1. " in text and "\n10. " in text and "\n11. " not in text
    assert f"4 more and the detail: {SITE}" in text
    assert length(text, SITE) <= MAX_LENGTH
    assert "…" in text  # long names are shortened, not dropped


def test_a_company_in_other_states_says_so() -> None:
    week: list[dict[str, object]] = [
        {"state": "CA", "company": "Essendant Co. - Carson", "employees": 300, "notice_key": "a"},
        {"state": "TX", "company": "Essendant Co.", "employees": 90, "notice_key": "b"},
        {"state": "GA", "company": "Essendant", "employees": None, "notice_key": "c"},
    ]
    text = format_week(group(week), dt.date(2026, 11, 30), SITE)
    assert "1. Essendant Co., CA (+GA, TX): 300" in text
    assert "2. Essendant Co., TX (+CA, GA): 90" in text
    assert "3. Essendant, GA (+CA, TX): ?" in text
    assert f"All of them: {SITE}" in text


def test_a_week_with_nothing_still_says_so() -> None:
    text = format_week([], dt.date(2026, 11, 30))
    assert "0 companies in 0 states, 0 employees." in text
