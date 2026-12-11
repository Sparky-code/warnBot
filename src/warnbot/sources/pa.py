"""Pennsylvania: the Department of Labor & Industry's WARN notices page.

L&I publishes no spreadsheet or dataset; the notices are typed into one page
on pa.gov as nested accordions (year, then month, then one panel per
employer), going back to 2023. The page answers automated requests and is
read whole each run. Each panel is free text with four labelled lines:

    355 Church Street, Westfield, PA  16950
    COUNTY:  Tioga
    # AFFECTED:  98
    EFFECTIVE DATE: beginning 12/31/2026; ending 2/6/2027
    CLOSURE OR LAYOFF: Closure

Pennsylvania does not publish the day a notice was filed, only the month it
is listed under. The notice date here is therefore the FIRST DAY OF THAT
MONTH, a placeholder and not a date the agency reported. There is no
received date or industry either.

The text is hand-typed, so values are read cautiously: the effective date is
the first date in its line (a range keeps its beginning only), and the number
affected is the number the line opens with (None for "TBD" and the like). A
panel that lists several sites, each with its own labelled lines, becomes one
row per site.
"""

from __future__ import annotations

import datetime as dt
import logging
import re
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import httpx

from warnbot import fetch

log = logging.getLogger(__name__)

STATE = "PA"
PAGE = (
    "https://www.pa.gov/agencies/dli/programs-services/workforce-development-home"
    "/warn-requirements/warn-notices"
)

# Label in a panel (without the '#' of '# AFFECTED') -> row field.
LABELS = {
    "COUNTY": "county",
    "COUNTIES": "county",
    "AFFECTED": "employees",
    "EFFECTIVE DATE": "effective_date",
    "EFFECTIVE DATES": "effective_date",
    "CLOSURE OR LAYOFF": "layoff_closure",
}
MONTHS = {
    name: number
    for number, name in enumerate(
        (
            "january",
            "february",
            "march",
            "april",
            "may",
            "june",
            "july",
            "august",
            "september",
            "october",
            "november",
            "december",
        ),
        start=1,
    )
}

NOT_A_COUNTY = {"various", "multiple", "statewide", "unknown", "tbd"}

_LABEL = re.compile(r"#?\s*([A-Z][A-Z /]{2,40}?)\s*:\s*(.*)")
_NUMERIC_DATE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4}|\d{2})\b")
_WRITTEN_DATE = re.compile(r"\b([A-Za-z]{3,9})\.? (\d{1,2}),? (\d{4})\b")
_CITY = re.compile(r"(?:^|, )([A-Za-z][A-Za-z .'-]*?),? PA\b")
_UPDATED = re.compile(r"\s*\(updated\)\s*$", re.IGNORECASE)
_INVISIBLE = re.compile("[​‌‍⁠﻿]")


def _text(value: Any) -> str:
    return re.sub(r"\s+", " ", _INVISIBLE.sub("", str(value))).strip() if value is not None else ""


def _classes(attrs: list[tuple[str, str | None]]) -> set[str]:
    return set((dict(attrs).get("class") or "").split())


class _Page(HTMLParser):
    """Collects (year, month, employer, text lines) for each employer panel.

    Accordion items nest: a month's item holds one item per employer, and the
    year is a heading above the month items. Only <div>s are tracked for
    nesting; the headings' levels vary from year to year and are ignored.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.entries: list[tuple[str, str, str, list[str]]] = []
        self.accordions = 0
        self._divs: list[str] = []  # what each open <div> is: "item", "text" or ""
        self._titles: list[str] = []  # titles of the open accordion items, outermost first
        self._lines: list[list[str]] = []  # text lines of the open accordion items
        self._year = ""
        self._capture = ""  # "title", "heading" or ""
        self._buffer: list[str] = []
        self._texts = 0  # open text <div>s

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        classes = _classes(attrs)
        if tag == "div":
            kind = ""
            if "cmp-accordion" in classes:
                self.accordions += 1
            if "cmp-accordion__item" in classes:
                kind = "item"
                self._titles.append("")
                self._lines.append([])
            elif "text" in classes and len(self._titles) >= 2:
                kind = "text"
                self._texts += 1
                self._break()
            self._divs.append(kind)
        elif tag == "span" and "cmp-accordion__title" in classes and self._titles:
            self._capture, self._buffer = "title", []
        elif tag in ("h1", "h2", "h3", "h4") and not self._titles:
            self._capture, self._buffer = "heading", []
        elif tag in ("br", "p", "li") and self._texts:
            self._break()

    def handle_endtag(self, tag: str) -> None:
        if tag == "span" and self._capture == "title":
            self._titles[-1] = _text("".join(self._buffer))
            self._capture = ""
        elif tag in ("h1", "h2", "h3", "h4") and self._capture == "heading":
            heading = _text("".join(self._buffer))
            if re.fullmatch(r"(19|20)\d{2}", heading):
                self._year = heading
            self._capture = ""
        elif tag in ("p", "li") and self._texts:
            self._break()
        elif tag == "div" and self._divs:
            kind = self._divs.pop()
            if kind == "text":
                self._texts -= 1
                self._break()
            elif kind == "item":
                title, lines = self._titles.pop(), self._lines.pop()
                if len(self._titles) == 1:  # an employer inside a month
                    kept = [line for line in (_text(x) for x in lines) if line]
                    self.entries.append((self._year, self._titles[0], title, kept))

    def handle_data(self, data: str) -> None:
        if self._capture:
            self._buffer.append(data)
        elif self._texts and self._lines:
            if not self._lines[-1]:
                self._lines[-1].append("")
            self._lines[-1][-1] += data

    def _break(self) -> None:
        if self._lines and self._lines[-1] and self._lines[-1][-1]:
            self._lines[-1].append("")


def _date(value: str) -> str | None:
    """The first date in the text: '12/1/26', '12/01/2026' or 'July 1, 2026' -> ISO."""
    found: list[tuple[int, int, int, int]] = []  # position, year, month, day
    for match in _NUMERIC_DATE.finditer(value):
        month, day, year = (int(part) for part in match.groups())
        found.append((match.start(), year + 2000 if year < 100 else year, month, day))
    for match in _WRITTEN_DATE.finditer(value):
        month = next((n for name, n in MONTHS.items() if name.startswith(match[1].lower())), 0)
        if month:
            found.append((match.start(), int(match.group(3)), month, int(match.group(2))))
    for _, year, month, day in sorted(found):
        try:
            return dt.date(year, month, day).isoformat()
        except ValueError:
            continue
    return None


def _int(value: str) -> int | None:
    """'98' and '1,250 (300 full time)' -> 98 and 1250; 'TBD' and '9,236 nationwide' -> None."""
    match = re.match(r"\d[\d,]*(?![\d/.])", value)
    if not match or "nationwide" in value.lower():
        return None
    return int(match.group(0).replace(",", ""))


def _county(value: str) -> str:
    """'Tioga' -> 'Tioga County', the form California's report uses.

    Only a single name is completed (no Pennsylvania county has two words);
    'Various', lists of counties and remarks are left as typed.
    """
    name = value.strip(" .;,")
    if re.fullmatch(r"[A-Za-z]+", name) and name.lower() not in NOT_A_COUNTY:
        return f"{name} County"
    return name


def _city(address: str) -> str | None:
    """'355 Church Street, Westfield, PA 16950' -> 'Westfield' (the first Pennsylvania city)."""
    match = _CITY.search(address)
    if not match or len(match.group(1).split()) > 3 or "County" in match.group(1):
        return None
    return match.group(1)


def _sites(lines: list[str]) -> tuple[list[dict[str, Any]], set[str]]:
    """A panel's lines as one dict of raw values per site, and the labels not recognised.

    Lines before the first label are the address; an unlabelled line after a
    label continues that label's value. A label that comes round again starts
    the next site, taking with it the unlabelled lines just before it.
    """
    sites: list[dict[str, Any]] = [{"address": []}]
    unknown: set[str] = set()
    last = "address"
    trailing: list[str] = []  # unlabelled lines since the last label
    for line in lines:
        match = _LABEL.fullmatch(line)
        field = LABELS.get(match.group(1).strip()) if match else None
        if match and field is None and match.group(1).strip() == match.group(1).strip().upper():
            unknown.add(match.group(1).strip())
            continue
        if not match or field is None:
            if last == "address":
                sites[-1]["address"].append(line)
            else:
                trailing.append(line)
            continue
        if field in sites[-1]:
            sites.append({"address": trailing})
        elif trailing:
            sites[-1][last] = " ".join([sites[-1][last], *trailing])
        trailing = []
        sites[-1][field] = match.group(2)
        last = field
    if trailing:
        sites[-1][last] = " ".join([sites[-1][last], *trailing])
    return sites, unknown


def parse(page: str) -> list[dict[str, Any]]:
    """Rows from the page's HTML; panels without an employer or a year and month are skipped."""
    reader = _Page()
    reader.feed(page)
    reader.close()
    if not reader.accordions:
        raise ValueError(f"No notice accordions found: is this the page at {PAGE}?")
    rows: list[dict[str, Any]] = []
    unknown: set[str] = set()
    odd_months: set[str] = set()
    for year, month, company, lines in reader.entries:
        number = MONTHS.get(month.lower())
        if not number:
            odd_months.add(month)
        if not company or not year or not number:
            continue
        sites, strange = _sites(lines)
        unknown |= strange
        notice_date = dt.date(int(year), number, 1).isoformat()
        for site in sites:
            address = ", ".join(site["address"])
            rows.append(
                {
                    "state": STATE,
                    "county": _county(site.get("county", "")),
                    "notice_date": notice_date,
                    "processed_date": None,
                    "effective_date": _date(site.get("effective_date", "")),
                    "company": company,
                    "layoff_closure": site.get("layoff_closure", ""),
                    "employees": _int(site.get("employees", "")),
                    "address": address,
                    "industry": None,
                    "city": _city(address),
                    "region": None,
                    # The state publishes the month only; the day is a placeholder.
                    "date_precision": "month",
                    # A panel is one filing, whatever its sites; an amended
                    # one is retitled "(UPDATED)" in place.
                    "notice_ref": f"{_UPDATED.sub('', company)} | {notice_date[:7]}",
                }
            )
    if unknown:
        log.warning("Unrecognised Pennsylvania label(s), ignored: %s", ", ".join(sorted(unknown)))
    if odd_months:
        log.warning(
            "Pennsylvania section(s) that are not a month, skipped: %s",
            ", ".join(sorted(odd_months)),
        )
    return rows


def load(
    url: str | None = None, file: str | Path | None = None
) -> tuple[list[dict[str, Any]], str]:
    """The page's rows and where they came from (a saved HTML file, or the page's URL)."""
    if file:
        return parse(Path(file).read_text(encoding="utf-8")), str(file)
    origin = url or PAGE
    res = httpx.get(
        origin,
        headers={"User-Agent": fetch.USER_AGENT, "Accept": "text/html"},
        timeout=fetch.TIMEOUT,
        follow_redirects=True,
    )
    res.raise_for_status()
    return parse(res.text), origin
