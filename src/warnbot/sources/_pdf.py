"""Reads a table printed in a PDF: its records, each column's text.

Several states publish their WARN list only as a PDF of a spreadsheet.
pypdf lays a page's text out as it is printed, so a table comes out as
lines with its columns at fixed positions. A source names its columns by
the label printed in the heading and says which column starts a record
(a date, usually); `table` finds the heading on each page, assigns every
run of text on a line to the column whose label sits nearest above it,
and joins a cell that wraps onto further lines to the record it belongs
to. Columns are found on every page afresh, since a page may be laid out a
little differently from the one before.

What a column holds is left to the source: a cell is the text as printed,
runs of spaces made one.
"""

from __future__ import annotations

import datetime as dt
import io
import itertools
import re
from collections.abc import Sequence
from dataclasses import dataclass

from pypdf import PdfReader

# Text runs: words joined by single spaces; two or more spaces part columns.
_RUN = re.compile(r"\S+(?: \S+)*")
# A page's number printed under the table: "1", "2 of 3", "Page 2".
_PAGE_NUMBER = re.compile(r"^\s*(?:page\s+)?\d{1,3}(?:\s+of\s+\d{1,3})?\s*$", re.IGNORECASE)
# A date printed hard against the text before it: "Multiple Counties1/8/2026".
_GLUED = re.compile(r"(?<=[A-Za-z)])(?=\d{1,2}/\d{1,2}/\d{2,4}\b)")


@dataclass(frozen=True)
class Column:
    name: str  # what the source calls it
    label: str  # a word or words printed in the heading above it


def pages(data: bytes) -> list[list[str]]:
    """Each page's text as printed, line by line."""
    reader = PdfReader(io.BytesIO(data))
    return [
        (page.extract_text(extraction_mode="layout") or "").splitlines() for page in reader.pages
    ]


def _heading(lines: list[str], columns: Sequence[Column]) -> tuple[int, list[float]] | None:
    """(the last heading line, each column's centre) on a page, or None.

    The heading may run over several lines; each label is looked for in
    the first line holding the first label and the few lines after it, to
    the right of the label before it, and taken from the highest line that
    has it.
    """
    first = next((i for i, line in enumerate(lines) if columns[0].label in line), None)
    if first is None:
        return None
    block = lines[first : first + 4]
    centres: list[float] = []
    last = first
    left = 0
    for column in columns:
        found = None
        for offset, line in enumerate(block):
            at = line.find(column.label, max(0, left - len(column.label)))
            if at >= 0:
                found = (at, offset)  # the highest line holding it: a record may repeat a word
                break
        if found is None:
            return None
        at, offset = found
        centres.append(at + len(column.label) / 2)
        last = max(last, first + offset)
        left = at + len(column.label)
    return last, centres


def _spans(line: str) -> list[tuple[int, int, str]]:
    """The line's runs of text as (start, end, text), a glued date split off where it is printed."""
    spans: list[tuple[int, int, str]] = []
    for run in _RUN.finditer(line):
        cuts = [
            run.start(),
            *(run.start() + m.start() for m in _GLUED.finditer(run.group())),
            run.end(),
        ]
        for left, right in itertools.pairwise(cuts):
            text = line[left:right].strip()
            if text:
                spans.append((left, right, text))
    return spans


def runs(line: str) -> list[str]:
    """The line's runs of text, left to right, a date glued to text before it set apart."""
    return [text for _, _, text in _spans(line)]


def _cells(line: str, centres: list[float]) -> list[list[str]]:
    """The line's text runs, by column: each goes to the column nearest its centre."""
    cells: list[list[str]] = [[] for _ in centres]
    for start, end, text in _spans(line):
        middle = (start + end) / 2
        index = min(range(len(centres)), key=lambda i: abs(centres[i] - middle))
        cells[index].append(text)
    return cells


def table(
    data: bytes,
    columns: Sequence[Column],
    key: str,
    starts: re.Pattern[str],
    stop: re.Pattern[str] | None = None,
) -> list[dict[str, str]]:
    """The records of the table in a PDF.

    A record starts on a line whose `key` column matches `starts`; the lines
    after it, up to the next such line, continue its cells. Lines before a
    page's first record (titles, the heading) are left out, and so are a
    line that repeats a label of the heading and a page number. A line matching `stop` (a
    totals line, a footer) ends the page's table. A page with no heading of
    its own is read with the last one found.
    """
    names = [column.name for column in columns]
    keyed = names.index(key)
    labels = {column.label for column in columns}
    records: list[dict[str, list[str]]] = []
    centres: list[float] | None = None
    for lines in pages(data):
        found = _heading(lines, columns)
        start = 0
        if found:
            start, centres = found[0] + 1, found[1]
        if centres is None:
            continue
        current: dict[str, list[str]] | None = None
        for line in lines[start:]:
            if stop and stop.search(line):
                break
            if not line.strip() or any(label in line for label in labels if len(label) > 4):
                continue
            if _PAGE_NUMBER.match(line):
                continue
            cells = _cells(line, centres)
            if starts.match(" ".join(cells[keyed])):
                current = {name: list(cell) for name, cell in zip(names, cells, strict=True)}
                records.append(current)
            elif current is not None:
                for name, cell in zip(names, cells, strict=True):
                    current[name].extend(cell)
    return [{name: " ".join(cell) for name, cell in record.items()} for record in records]


_DATE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4}|\d{2})\b")


def date(text: str) -> str | None:
    """The first 'M/D/YYYY' or 'M/D/YY' in the text, as an ISO date."""
    match = _DATE.search(text)
    if not match:
        return None
    month, day, year = (int(part) for part in match.groups())
    year += 2000 if year < 100 else 0
    try:
        return dt.date(year, month, day).isoformat()
    except ValueError:
        return None


def number(text: str) -> int | None:
    """The leading number: '120 (31 in ID)' -> 120, '1,250' -> 1250.

    Without one, a number in brackets: '(1 in ID)' -> 1. Else None.
    """
    match = re.match(r"\s*(\d[\d,]*)\b", text) or re.search(r"\((\d[\d,]*)\b", text)
    return int(match.group(1).replace(",", "")) if match else None


def since(years: int = 1) -> dt.date:
    """1 January of the year `years` before the current one."""
    return dt.date(dt.datetime.now(dt.UTC).year - years, 1, 1)
