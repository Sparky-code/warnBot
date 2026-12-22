from __future__ import annotations

import datetime as dt
import io

from PIL import Image

from warnbot import mapimage, usmap
from warnbot.company import group

WEEK = dt.date(2026, 12, 14), dt.date(2026, 12, 21)


def _rows() -> list[dict[str, object]]:
    return [
        {"state": "CA", "company": "Acme", "employees": 2000, "notice_key": "a"},
        {"state": "TX", "company": "Lone", "employees": None, "notice_key": "b"},
    ]


def _pixel(png: bytes, state: str) -> tuple[int, ...]:
    """The colour at a point (in the outlines' coordinates) well inside the state."""
    image = Image.open(io.BytesIO(png)).convert("RGB")
    view_w = float(usmap.outlines()["viewBox"].split()[2])
    scale = mapimage._MAP_WIDTH / view_w
    points = {"CA": (100, 300), "TX": (450, 470), "OH": (720, 250)}
    x, y = points[state]
    found: tuple[int, ...] = image.getpixel(
        (round(mapimage._MAP_LEFT + x * scale), round(mapimage._MAP_TOP + y * scale))
    )  # type: ignore[assignment]
    return found


def test_the_picture_shades_the_week_as_the_page_does() -> None:
    picture = mapimage.render(group(_rows()), *WEEK, have={"CA", "TX", "OH"})
    image = Image.open(io.BytesIO(picture.png))
    assert image.size == (mapimage.WIDTH, mapimage.HEIGHT)
    dark = tuple(int(usmap.LIGHT[-1][i : i + 2], 16) for i in (1, 3, 5))
    assert max(abs(a - b) for a, b in zip(_pixel(picture.png, "CA"), dark, strict=True)) < 8
    assert _pixel(picture.png, "OH") == mapimage._colours()["surface"]  # read, no notices
    assert _pixel(picture.png, "TX") != _pixel(picture.png, "OH")  # notices, no count


def test_alt_text_gives_the_figures() -> None:
    picture = mapimage.render(group(_rows()), *WEEK, have={"CA", "TX"})
    assert "week of Dec 14 to 20, 2026" in picture.alt
    assert "California 2,000 employees; Texas no count given." in picture.alt
    assert "not read by warnBot: " in picture.alt and "Nevada" in picture.alt
    assert "Ohio" in picture.alt  # never answered, so not read


def test_alt_text_stays_within_mastodon_s_limit() -> None:
    found = {code: usmap.Figures(employees=1000 + i, companies=1) for i, code in
             enumerate(usmap.outlines()["states"])}  # fmt: skip
    text = mapimage.alt_text(found, set(found), "Dec 14 to 20, 2026")
    assert len(text) <= mapimage.ALT_LIMIT and "more states" in text


def test_tokens_convert_to_srgb() -> None:
    assert mapimage._oklch("1 0 0") == (255, 255, 255)
    assert mapimage._oklch("0 0 0") == (0, 0, 0)
    assert mapimage._colours()["surface"][0] > 250


def test_periods_read_naturally() -> None:
    assert mapimage._period(*WEEK) == "Dec 14 to 20, 2026"
    assert mapimage._period(dt.date(2026, 11, 30), dt.date(2026, 12, 7)) == "Nov 30 to Dec 6, 2026"
    assert (
        mapimage._period(dt.date(2026, 12, 28), dt.date(2027, 1, 4))
        == "Dec 28, 2026 to Jan 3, 2027"
    )
