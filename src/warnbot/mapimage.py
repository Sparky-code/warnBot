"""The week's map as a picture, for the weekly post.

The same map the page leads with, for the week the post lists: each state
shaded by the employees its notices affect, white for none, hatched where
warnBot does not read the state, with the shades' legend under it. Drawn
with Pillow from the outlines usmap uses (plain polygons), in the light
theme's colours, and given alt text that carries the figures, since a
picture alone would leave screen-reader users out.
"""

from __future__ import annotations

import datetime as dt
import io
import math
import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from . import sources, usmap
from .company import Group

WIDTH, HEIGHT = 1200, 900  # the picture, in pixels
SCALE = 2  # drawn this many times larger, then shrunk, for smooth edges
ALT_LIMIT = 1500  # Mastodon's limit for a picture's description
_TOKENS = Path(__file__).parent / "site_assets" / "tokens.css"
_MAP_TOP, _MAP_LEFT, _MAP_WIDTH = 124, 80, 1040  # 651 high: to 775


@dataclass
class Picture:
    png: bytes
    alt: str


def _oklch(value: str) -> tuple[int, int, int]:
    """An `oklch(L C H)` colour as sRGB."""
    lightness, chroma, hue = (float(v) for v in value.split())
    a = chroma * math.cos(math.radians(hue))
    b = chroma * math.sin(math.radians(hue))
    l_ = (lightness + 0.3963377774 * a + 0.2158037573 * b) ** 3
    m_ = (lightness - 0.1055613458 * a - 0.0638541728 * b) ** 3
    s_ = (lightness - 0.0894841775 * a - 1.2914855480 * b) ** 3
    linear = (
        4.0767416621 * l_ - 3.3077115913 * m_ + 0.2309699292 * s_,
        -1.2684380046 * l_ + 2.6097574011 * m_ - 0.3413193965 * s_,
        -0.0041960863 * l_ - 0.7034186147 * m_ + 1.7076147010 * s_,
    )

    def encode(c: float) -> int:
        c = min(1.0, max(0.0, c))
        c = 12.92 * c if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055
        return round(c * 255)

    r, g, b_ = (encode(c) for c in linear)
    return r, g, b_


@cache
def _colours() -> dict[str, tuple[int, int, int]]:
    """The light theme's colour roles, from the shared tokens."""
    light = _TOKENS.read_text(encoding="utf-8").split("Colour roles: light", 1)[1].split("}", 1)[0]
    return {
        name: _oklch(value) for name, value in re.findall(r"--([\w-]+):\s*oklch\(([^)]*)\)", light)
    }


def _hex(value: str) -> tuple[int, int, int]:
    r, g, b = (int(value[i : i + 2], 16) for i in (1, 3, 5))
    return r, g, b


def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    return ImageFont.load_default(size=size * SCALE)


def _rings(d: str, scale: float, left: float, top: float) -> list[list[tuple[float, float]]]:
    """An outline's polygons (its path is only M, L and Z), placed on the canvas."""
    found = []
    for part in re.split(r"M", d):
        points = [
            (left + float(x) * scale, top + float(y) * scale)
            for x, y in re.findall(r"(-?[\d.]+),(-?[\d.]+)", part)
        ]
        if len(points) > 2:
            found.append(points)
    return found


def _period(start: dt.date, end: dt.date) -> str:
    last = end - dt.timedelta(days=1)
    if start.month == last.month:
        return f"{start:%b} {start.day} to {last.day}, {last.year}"
    if start.year == last.year:
        return f"{start:%b} {start.day} to {last:%b} {last.day}, {last.year}"
    return f"{start:%b} {start.day}, {start.year} to {last:%b} {last.day}, {last.year}"


def alt_text(found: dict[str, usmap.Figures], read: set[str], period: str) -> str:
    """The picture in words: every shaded state's figures, largest first."""
    names = {code: s["name"] for code, s in usmap.outlines()["states"].items()}
    head = (
        "Map of the United States, each state shaded darker purple the more employees"
        f" its WARN layoff notices affect, for notices new the week of {period}."
    )
    order = sorted(found, key=lambda c: (-found[c].employees, names.get(c, c)))
    parts = []
    for code in order:
        f = found[code]
        count = f"{f.employees:,} employees" if f.employees else "no count given"
        parts.append(f"{names.get(code, code)} {count}")
    unread = ", ".join(sorted(names[c] for c in names if c not in read))
    tail = " Every other state warnBot reads had none." + (
        f" Hatched, not read by warnBot: {unread}." if unread else ""
    )
    # As many states as fit, largest first; the rest are counted.
    for shown in range(len(parts), -1, -1):
        more = len(parts) - shown
        listed = "; ".join(parts[:shown]) + (f"; and {more} more states" if more else "")
        if not shown:
            listed = f"{more} states had notices" if more else ""
        text = head + (f" {listed}." if listed else "") + tail
        if len(text) <= ALT_LIMIT:
            return text
    return text[:ALT_LIMIT]


def render(
    groups: list[Group],
    start: dt.date,
    end: dt.date,
    have: set[str] | None = None,
    site: str | None = None,
) -> Picture:
    """The week's map: `groups` are company.group() of the week's rows, as posted.

    `have` is the states warnBot holds notices for, as for the page's map.
    """
    shapes = usmap.outlines()
    states: dict[str, dict[str, str]] = shapes["states"]
    read = {s for s in sources.SOURCES if s in states and (have is None or s in have)}
    found = usmap.tally(groups)
    bounds = usmap.breaks([usmap.value(f) for f in found.values()])
    colours = _colours()
    ramp = [colours["surface"], *(_hex(c) for c in usmap.LIGHT)]
    text, muted = colours["text"], colours["text-muted"]
    period = _period(start, end)

    s = SCALE
    image = Image.new("RGB", (WIDTH * s, HEIGHT * s), colours["surface"])
    draw = ImageDraw.Draw(image)
    draw.text((40 * s, 32 * s), "WARN layoff notices, week of " + period, text, _font(34))
    draw.text((40 * s, 78 * s), "Employees affected, by state", muted, _font(24))

    _, _, view_w, _ = (float(v) for v in shapes["viewBox"].split())
    scale = _MAP_WIDTH / view_w * s
    hatch = Image.new("L", image.size, 0)
    hatch_draw = ImageDraw.Draw(hatch)
    outlines = []
    for code, shape in states.items():
        rings = _rings(shape["d"], scale, _MAP_LEFT * s, _MAP_TOP * s)
        outlines += rings
        if code not in read:
            for ring in rings:
                hatch_draw.polygon(ring, fill=255)
            continue
        fill = ramp[usmap.shade(usmap.value(found.get(code)), bounds)]
        for ring in rings:
            draw.polygon(ring, fill=fill)
    _hatch(image, hatch, colours["surface-variant"], muted)
    for ring in outlines:
        draw.line([*ring, ring[0]], fill=muted, width=max(1, s), joint="curve")

    _legend(draw, image, bounds, ramp, colours, 800)
    where = "warnBot, from state agencies' WARN notices" + (f" · {site}" if site else "")
    draw.text((40 * s, 856 * s), where, muted, _font(18))

    out = io.BytesIO()
    image.resize((WIDTH, HEIGHT), Image.Resampling.LANCZOS).save(out, "PNG", optimize=True)
    return Picture(out.getvalue(), alt_text(found, read, period))


def _hatch(
    image: Image.Image,
    mask: Image.Image,
    ground: tuple[int, int, int],
    line: tuple[int, int, int],
    box: tuple[int, int, int, int] | None = None,
) -> None:
    """Fill `mask` (or `box`) on `image` with diagonal lines, as the page hatches unread states."""
    s = SCALE
    layer = Image.new("RGB", image.size, ground)
    lines = ImageDraw.Draw(layer)
    faint = tuple(round(g + (c - g) * 0.45) for g, c in zip(ground, line, strict=True))
    w, h = image.size
    for x in range(-h, w, 9 * s):
        lines.line([(x, h), (x + h, 0)], fill=faint, width=2 * s)
    if box is not None:
        mask = Image.new("L", image.size, 0)
        ImageDraw.Draw(mask).rectangle(box, fill=255)
    image.paste(layer, (0, 0), mask)


def _legend(
    draw: ImageDraw.ImageDraw,
    image: Image.Image,
    bounds: list[int],
    ramp: list[tuple[int, int, int]],
    colours: dict[str, tuple[int, int, int]],
    top: int,
) -> None:
    s = SCALE
    font = _font(20)
    items: list[tuple[int | None, str]] = [(0, "None")]
    items += [
        (usmap.shade(b, bounds), r) for b, r in zip(bounds, usmap.ranges(bounds), strict=True)
    ]
    items.append((None, "Not read"))
    x = 40 * s
    for step, label in items:
        room = 46 + round(draw.textlength(label, font=font) / s)
        if x + room * s > (WIDTH - 40) * s:  # wrap; the picture leaves room for a second row
            x, top = 40 * s, top + 30
        box = (x, (top + 4) * s, x + 36 * s, (top + 24) * s)
        if step is None:
            _hatch(
                image,
                Image.new("L", image.size, 0),
                colours["surface-variant"],
                colours["text-muted"],
                box,
            )
        else:
            draw.rectangle(box, fill=ramp[step])
        draw.rectangle(box, outline=colours["text-muted"], width=s)
        draw.text((x + 46 * s, top * s), label, colours["text"], font)
        x += (room + 32) * s
