"""Georgia: rows from TCSG's public WARN list (fixture: five real records, trimmed)."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import pytest

from warnbot.sources import ga

FIXTURE = Path(__file__).parent / "fixtures" / "ga" / "notices.json"

# The page's table settings as TCSG's script declares them, cut to what is read.
CONFIG: dict[str, Any] = {
    "serverSide": True,
    "ajax": {
        "url": "https://www.tcsg.edu/wp-admin/admin-ajax.php",
        "type": "POST",
        "data": {
            "action": "gv_datatables_data",
            "view_id": 77460,
            "nonce": "0123456789",
            "getData": False,
            "shortcode_atts": {"id": 77460, "detail": None},
        },
    },
    "columns": [{"name": name} for name in ga.COLUMNS],
}


def page(config: dict[str, Any]) -> str:
    return f"<script>(function() {{ const config = {json.dumps(config)}; }})();</script>"


def payload(*records: Any) -> dict[str, Any]:
    return {"recordsTotal": len(records), "data": list(records)}


def test_load_reads_a_saved_answer() -> None:
    rows, origin = ga.load(None, FIXTURE)
    assert origin == str(FIXTURE)
    assert len(rows) == 5
    assert rows[0] == {
        "state": "GA",
        "county": "",
        "notice_date": "2023-01-17",
        "processed_date": None,
        "effective_date": None,
        "company": "Dexter Axle Company",
        "layoff_closure": "",
        "employees": 67,
        "address": "",
        "industry": None,
        "city": None,
        "region": None,
        "notice_ref": "GA202200071",
    }


def test_records_come_as_lists_or_keyed_objects() -> None:
    rows, _ = ga.load(None, FIXTURE)
    by_company = {r["company"]: r for r in rows}
    assert by_company["OA Logistics"]["employees"] == 345  # an object with a map marker
    assert by_company["Bed Bath & Beyond Inc"]["notice_date"] == "2023-04-25"  # entity decoded
    assert by_company["Flock"]["notice_date"] == "2026-12-02"


def test_records_without_a_company_or_date_are_skipped() -> None:
    rows = ga.parse(
        payload(
            ["<a href='#'>GA1</a>", "", "January 17, 2023", "67", ""],
            ["<a href='#'>GA2</a>", "No Date Inc", "", "12", ""],
            ["<a href='#'>GA3</a>", "Bad Date Inc", "17/01/2023", "12", ""],
            "not a record",
            ["<a href='#'>GA4</a>", "Kept LLC", "March 3, 2025", "1,250", ""],
            ["<a href='#'>GA5</a>", "No Count LLC", "March 4, 2025", "", ""],
        )
    )
    assert [(r["company"], r["notice_date"], r["employees"]) for r in rows] == [
        ("Kept LLC", "2025-03-03", 1250),
        ("No Count LLC", "2025-03-04", None),
    ]


def test_columns_are_read_by_name(caplog: pytest.LogCaptureFixture) -> None:
    columns = ["gv_date_created", "gv_12", "gv_4", "gv_97"]
    with caplog.at_level(logging.WARNING, logger="warnbot.sources.ga"):
        rows = ga.parse(payload(["May 1, 2024", "30303", "Moved Co", "40"]), columns)
    assert (rows[0]["company"], rows[0]["notice_date"], rows[0]["employees"]) == (
        "Moved Co",
        "2024-05-01",
        40,
    )
    assert "Unrecognised Georgia table column(s), ignored: gv_12" in caplog.text


def test_known_columns_do_not_warn(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="warnbot.sources.ga"):
        ga.load(None, FIXTURE)
    assert caplog.text == ""


@pytest.mark.parametrize("bad", [[], {"error": "nonce"}, {"data": "no"}, None])
def test_a_bad_payload_is_an_error(bad: Any) -> None:
    with pytest.raises(ValueError, match="Expected an object with a list of records"):
        ga.parse(bad)


def test_a_missing_column_is_an_error() -> None:
    with pytest.raises(ValueError, match=r"no longer has column.*gv_date_created"):
        ga.parse(payload(), ["gv_96", "gv_4"])


def test_a_cut_off_list_is_an_error() -> None:
    cut = {"recordsTotal": 295, "data": [["", "Only One", "May 1, 2024", "4", ""]]}
    with pytest.raises(ValueError, match="sent 1 of 295 records"):
        ga.parse(cut)


def test_the_request_is_built_from_the_page() -> None:
    endpoint, form, columns = ga.list_request(ga.table_config(page(CONFIG)))
    assert endpoint == "https://www.tcsg.edu/wp-admin/admin-ajax.php"
    assert columns == list(ga.COLUMNS)
    assert form["length"] == "-1"
    assert form["action"] == "gv_datatables_data"
    assert form["nonce"] == "0123456789"
    assert form["getData"] == "false"
    assert form["shortcode_atts[id]"] == "77460"
    assert form["shortcode_atts[detail]"] == ""
    assert form["columns[1][name]"] == "gv_4"


def test_a_page_without_table_settings_is_an_error() -> None:
    with pytest.raises(ValueError, match="No table settings"):
        ga.table_config("<html><body>Maintenance</body></html>")


def test_an_endpoint_on_another_site_is_refused() -> None:
    elsewhere = {**CONFIG, "ajax": {**CONFIG["ajax"], "url": "https://example.com/x"}}
    with pytest.raises(ValueError, match="No table settings"):
        ga.table_config(page(elsewhere))
