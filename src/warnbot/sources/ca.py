"""California: the EDD's WARN report (fetch.py finds it, parse.py reads it).

The report is not append-only. The EDD replaces the whole workbook, and a new
version can lack rows an earlier one had: the workbook saved on 2026-12-10
had 639 rows, none processed after 2026-12-02, where the one read on
2026-12-09 had 652. The 14 rows that vanished (processed 2026-12-02 to
2026-12-07) were exactly the notices posted from the earlier version. So a
row count that falls is not an error, the report is no record of what was
ever published, and rows may come back later. store.py keeps every row it
has seen and keys notices by their content, so a row that returns is neither
stored twice nor posted again.
"""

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
