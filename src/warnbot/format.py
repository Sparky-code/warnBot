"""Turn a WARN notice into a Mastodon post."""

from __future__ import annotations

import re
from typing import Any

MAX_LENGTH = 500  # Mastodon's default status limit
TAGS = "#CAWARN #layoffs #California"

# EDD's industry column is a NAICS sector ("62 Healthcare and Social
# Assistance"); the code picks a tag people already follow. Sectors without
# a widely used tag get none.
SECTOR_TAGS = {
    "11": "#Agriculture",
    "21": "#Mining",
    "22": "#Utilities",
    "23": "#Construction",
    "31": "#Manufacturing",
    "42": "#Wholesale",
    "44": "#Retail",
    "48": "#Logistics",
    "51": "#Tech",
    "52": "#Finance",
    "53": "#RealEstate",
    "61": "#Education",
    "62": "#Healthcare",
    "71": "#Entertainment",
    "72": "#Hospitality",
    "92": "#Government",
}


LEGAL_SUFFIXES = {
    "inc",
    "incorporated",
    "llc",
    "corp",
    "corporation",
    "ltd",
    "lp",
    "llp",
    "pc",
    "pllc",
}
MAX_TAG = 40  # longer names make unreadable tags


def _camel_tag(words: list[str]) -> str | None:
    tag = "".join(w[:1].upper() + w[1:] for w in words)
    if not tag or not any(c.isalpha() for c in tag) or len(tag) > MAX_TAG:
        return None
    return "#" + tag


def _company_tag(company: str | None) -> str | None:
    """The public-facing company name as a tag.

    'TJX Companies, Inc. dba T.J. Maxx' -> '#TJMaxx',
    'Uber Technologies, Inc. (1655 3rd Street)' -> '#UberTechnologies',
    'Intel Corporation - Robert Noyce Building' -> '#Intel'.
    A name too long for a readable tag falls back to its first word.
    """
    name = re.sub(r"\(.*", "", company or "")  # bracketed site or brand, even unclosed
    name = re.split(r"\s(?:dba|d/b/a)\s", name, flags=re.IGNORECASE)[-1]
    name = name.split(" - ")[0]  # " - Lodi", " - Maude Ave."
    name = re.sub(r"['\u2019.]", "", name)  # Dreyer's, T.J., L.L.C.
    words = re.findall(r"[^\W_]+", name)
    while words and words[-1].lower() in LEGAL_SUFFIXES:
        words.pop()
    if words and words[0].lower() == "the" and len(words) > 1:
        words = words[1:]  # so a long name falls back to its first real word
    return _camel_tag(words) or (_camel_tag(words[:1]) if len(words) > 1 else None)


def _county_tag(county: str | None) -> str | None:
    """'Los Angeles County' -> '#LosAngelesCounty'."""
    return _camel_tag(re.findall(r"[^\W_]+", county or ""))


def _sector_tag(industry: str | None) -> str | None:
    """'31-33 Manufacturing' -> '#Manufacturing' (by the first sector code)."""
    match = re.match(r"\s*(\d{2})", industry or "")
    return SECTOR_TAGS.get(match.group(1)) if match else None


def hashtags(notice: dict[str, Any]) -> str:
    extra = (
        _company_tag(notice.get("company")),
        _county_tag(notice.get("county")),
        _sector_tag(notice.get("industry")),
    )
    return " ".join([TAGS, *(t for t in extra if t)])


def _kind(layoff_closure: str | None) -> str:
    """'Layoff Permanent' -> 'Layoff (permanent)'; unknown text passes through."""
    words = (layoff_closure or "").split()
    if not words:
        return "WARN notice"
    head, rest = words[0].capitalize(), " ".join(words[1:]).lower()
    return f"{head} ({rest})" if rest else head


def _effective(notice: dict[str, Any]) -> str | None:
    start, end = notice.get("effective_from"), notice.get("effective_to")
    if not start:
        return None
    return f"effective {start}" if start == end or not end else f"effective {start} to {end}"


def format_notice(notice: dict[str, Any]) -> str:
    """A post of at most MAX_LENGTH characters describing one notice."""
    employees = notice.get("employees")
    people = (
        f"{employees} employee{'s' if employees != 1 else ''}" if employees is not None else None
    )
    where = " · ".join(p for p in (notice.get("county"), people) if p)
    when = " · ".join(p for p in (f"Notice {notice['notice_date']}", _effective(notice)) if p)
    tail = "\n".join(p for p in (where, when, hashtags(notice)) if p)

    kind = _kind(notice.get("layoff_closure"))
    company = notice.get("company") or "Unknown company"
    # The company name is the only free-length part; trim it to fit.
    room = MAX_LENGTH - len(tail) - len(kind) - len(": ") - 1
    if len(company) > room:
        company = company[: max(1, room - 1)].rstrip() + "…"
    return f"{kind}: {company}\n{tail}"


INTRO = """\
Hello! I'm a bot that posts California WARN Act layoff notices as the \
Employment Development Department (EDD) publishes them.

Each post is one notice: the company, the county, how many employees, and the \
notice and effective dates. I check EDD's report every morning, Pacific time.

Source: https://edd.ca.gov/en/jobs_and_training/Layoff_Services_WARN
Code: https://github.com/Sparky-code/warnBot

#CAWARN #layoffs #California"""
