"""Reads one plain HTML table: its headings and its records, each cell as text."""

from __future__ import annotations

import re
from html.parser import HTMLParser


def text(value: object) -> str:
    """The value as text with runs of whitespace made one space."""
    return re.sub(r"\s+", " ", str(value)).strip() if value is not None else ""


class _Table(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tables: list[list[list[str]]] = []  # table -> row -> cells
        self._depth = 0
        self._row: list[str] | None = None
        self._cell: list[str] | None = None

    def _close_cell(self) -> None:
        if self._cell is not None and self._row is not None:
            self._row.append(text("".join(self._cell)))
        self._cell = None

    def _close_row(self) -> None:
        self._close_cell()
        if self._row and self.tables:
            self.tables[-1].append(self._row)
        self._row = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "table":
            self._depth += 1
            if self._depth == 1:
                self.tables.append([])
        elif self._depth != 1:
            return
        elif tag == "tr":
            self._close_row()  # some rows are never closed
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._close_cell()
            self._cell = []
        elif tag == "br" and self._cell is not None:
            self._cell.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag == "table" and self._depth:
            if self._depth == 1:
                self._close_row()
            self._depth -= 1
        elif self._depth != 1:
            return
        elif tag in ("td", "th"):
            self._close_cell()
        elif tag == "tr":
            self._close_row()

    def handle_data(self, data: str) -> None:
        if self._depth == 1 and self._cell is not None:
            self._cell.append(data)


def read(html: str, heading: str) -> tuple[list[str], list[list[str]]]:
    """(headings in lower case, records) of the first table that has `heading`.

    The headings are the first line holding `heading`, whether its cells are
    <th> or <td>; the records are the lines after it. Raises ValueError when
    no table has one: the page is not the one expected.
    """
    parser = _Table()
    parser.feed(html)
    parser.close()
    wanted = heading.lower()
    for table in parser.tables:
        for index, row in enumerate(table):
            headings = [cell.lower() for cell in row]
            if wanted in headings:
                return headings, table[index + 1 :]
    raise ValueError(f"No table with a {heading!r} column")
