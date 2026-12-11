"""California: the EDD's WARN report (fetch.py finds it, parse.py reads it)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from warnbot import fetch
from warnbot.parse import parse_report

STATE = "CA"
PAGE = fetch.WARN_PAGE


def load(
    url: str | None = None, file: str | Path | None = None
) -> tuple[list[dict[str, Any]], str]:
    """The report's rows and where they came from (a file, or the report's URL)."""
    if file:
        data, origin = Path(file).read_bytes(), str(file)
    else:
        origin = url or fetch.find_report_url()
        data = fetch.download(origin)
    return [{**row, "state": STATE} for row in parse_report(data)], origin
