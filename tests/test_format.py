from __future__ import annotations

from typing import Any

import pytest

from warnbot.format import MAX_LENGTH, _company_tag, format_notice, hashtags


def notice(**overrides: Any) -> dict[str, Any]:
    base = {
        "company": "Example Corp",
        "county": "Santa Clara County",
        "employees": 120,
        "notice_date": "2026-11-14",
        "effective_from": "2027-01-15",
        "effective_to": "2027-01-15",
        "layoff_closure": "Layoff Permanent",
        "industry": "51 Information",
    }
    base.update(overrides)
    return base


def test_typical_notice() -> None:
    assert format_notice(notice()) == (
        "Layoff (permanent): Example Corp\n"
        "Santa Clara County · 120 employees\n"
        "Notice 2026-11-14 · effective 2027-01-15\n"
        "#CAWARN #layoffs #California #Example #SantaClaraCounty #Tech"
    )


def test_effective_range_and_closure_and_singular() -> None:
    text = format_notice(
        notice(employees=1, effective_to="2027-03-31", layoff_closure="Closure Permanent")
    )
    assert text.startswith("Closure (permanent): ")
    assert "1 employee\n" in text
    assert "effective 2027-01-15 to 2027-03-31" in text


def test_missing_fields_are_left_out() -> None:
    text = format_notice(
        notice(
            employees=None, effective_from=None, effective_to=None, layoff_closure="", industry=None
        )
    )
    assert text == (
        "WARN notice: Example Corp\nSanta Clara County\nNotice 2026-11-14\n"
        "#CAWARN #layoffs #California #Example #SantaClaraCounty"
    )


def test_long_company_names_are_trimmed_to_fit() -> None:
    text = format_notice(notice(company="X" * 2000))
    assert len(text) <= MAX_LENGTH
    assert "…" in text
    assert text.endswith(
        "#CAWARN #layoffs #California #SantaClaraCounty #Tech"
    )  # name too long to tag


def test_hashtags_from_county_and_sector() -> None:
    assert hashtags(notice(county="Los Angeles County", industry="31-33 Manufacturing")) == (
        "#CAWARN #layoffs #California #Example #LosAngelesCounty #Manufacturing"
    )
    # A sector without a common tag, and no county or company, add nothing.
    assert hashtags(notice(company=None, county=None, industry="81 Other Services")) == (
        "#CAWARN #layoffs #California"
    )


@pytest.mark.parametrize(
    ("company", "tag"),
    [
        ("TJX Companies, Inc. dba T.J. Maxx", "#TJMaxx"),
        ("Uber Technologies, Inc. (1655 3rd Street)", "#UberTechnologies"),
        ("Intel Corporation - Robert Noyce Building", "#Intel"),
        ("AWCS, LLC (Cottonwood Post-Acute Rehab", "#AWCS"),
        ("Acme L.L.C.", "#Acme"),
        ("Café Rouge Inc", "#CaféRouge"),
        ("123 LLC", None),
        ("Kaiser Foundation Hospitals and Kaiser Foundation Health Plan, Inc.", "#Kaiser"),
        ("The Neil Jones Food Company", "#NeilJonesFoodCompany"),
        ("X" * 60, None),
    ],
)
def test_company_tag(company: str, tag: str | None) -> None:
    assert _company_tag(company) == tag
