from __future__ import annotations

from pathlib import Path

import pytest

from tests.conftest import make_report, row
from warnbot import sources


def test_california_rows_carry_their_state(tmp_path: Path) -> None:
    path = tmp_path / "report.xlsx"
    path.write_bytes(make_report([row("Acme Corp", "2026-12-01", "2027-02-01", 25)]))
    rows, origin = sources.get("ca").load(None, path)
    assert origin == str(path)
    assert [r["state"] for r in rows] == ["CA"]


def test_a_state_without_a_source_is_refused() -> None:
    with pytest.raises(ValueError, match="No source for state 'ZZ'"):
        sources.get("ZZ")
