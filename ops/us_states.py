"""Write the state outlines the site's map draws, from us-atlas.

us-atlas (https://github.com/topojson/us-atlas, ISC licence, Census Bureau
cartographic boundaries) publishes the states already projected for a
975x610 picture (Albers USA: Alaska and Hawaii moved beside the rest). This
turns its TopoJSON into one SVG path per state, so the site needs no map
library and no geometry at build time:

    curl -sSfLO https://cdn.jsdelivr.net/npm/us-atlas@3/states-albers-10m.json
    uv run python ops/us_states.py states-albers-10m.json

It writes src/warnbot/site_assets/us-states.json: {"viewBox": ..., "states":
{"CA": {"name": "California", "d": "M...Z"}, ...}}. Run it again only to change the outlines.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

OUT = Path(__file__).parents[1] / "src" / "warnbot" / "site_assets" / "us-states.json"

POSTAL = {
    "01": "AL", "02": "AK", "04": "AZ", "05": "AR", "06": "CA", "08": "CO", "09": "CT",
    "10": "DE", "11": "DC", "12": "FL", "13": "GA", "15": "HI", "16": "ID", "17": "IL",
    "18": "IN", "19": "IA", "20": "KS", "21": "KY", "22": "LA", "23": "ME", "24": "MD",
    "25": "MA", "26": "MI", "27": "MN", "28": "MS", "29": "MO", "30": "MT", "31": "NE",
    "32": "NV", "33": "NH", "34": "NJ", "35": "NM", "36": "NY", "37": "NC", "38": "ND",
    "39": "OH", "40": "OK", "41": "OR", "42": "PA", "44": "RI", "45": "SC", "46": "SD",
    "47": "TN", "48": "TX", "49": "UT", "50": "VT", "51": "VA", "53": "WA", "54": "WV",
    "55": "WI", "56": "WY",
}  # fmt: skip


def _arcs(topo: dict[str, Any]) -> list[list[tuple[float, float]]]:
    """The arcs as points, undoing the quantised, delta-encoded storage."""
    (sx, sy), (tx, ty) = topo["transform"]["scale"], topo["transform"]["translate"]
    arcs = []
    for arc in topo["arcs"]:
        x = y = 0
        points = []
        for dx, dy in arc:
            x, y = x + dx, y + dy
            points.append((x * sx + tx, y * sy + ty))
        arcs.append(points)
    return arcs


def _ring(arcs: list[list[tuple[float, float]]], indexes: list[int]) -> str:
    points: list[tuple[float, float]] = []
    for i in indexes:
        arc = arcs[i] if i >= 0 else arcs[~i][::-1]
        points.extend(arc[1:] if points else arc)
    cleaned: list[str] = []
    for x, y in points:
        point = f"{x:.1f},{y:.1f}"
        if not cleaned or cleaned[-1] != point:
            cleaned.append(point)
    return "M" + "L".join(cleaned) + "Z"


def outlines(topo: dict[str, Any]) -> dict[str, dict[str, str]]:
    arcs = _arcs(topo)
    found = {}
    for geometry in topo["objects"]["states"]["geometries"]:
        polygons = geometry["arcs"]
        if geometry["type"] == "Polygon":
            polygons = [polygons]
        found[POSTAL[geometry["id"]]] = {
            "name": geometry["properties"]["name"],
            "d": "".join(_ring(arcs, ring) for polygon in polygons for ring in polygon),
        }
    return dict(sorted(found.items()))


def main(path: str) -> None:
    topo = json.loads(Path(path).read_text(encoding="utf-8"))
    data = {
        "source": "us-atlas 3 states-albers-10m (ISC licence, (c) Michael Bostock)",
        "viewBox": "0 0 975 610",
        "states": outlines(topo),
    }
    OUT.write_text(json.dumps(data, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"wrote {OUT} ({OUT.stat().st_size:,} bytes, {len(data['states'])} states)")


if __name__ == "__main__":
    main(sys.argv[1])
