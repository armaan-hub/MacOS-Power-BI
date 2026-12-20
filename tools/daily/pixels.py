"""Pixel readouts of a chart-canvas screenshot (the chart is one canvas item: its drawn marks are the only thing the driver can see of them).

Every function reads a PNG the driver saved (Pillow) and returns plain numbers; the journeys compare them with values computed in plain Python."""

from __future__ import annotations

from pathlib import Path

from PIL import Image


def load(path: str | Path) -> Image.Image:
    return Image.open(path).convert("RGB")


def hex_rgb(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)


def near(pixel: tuple[int, int, int], colour: tuple[int, int, int], tolerance: int = 40) -> bool:
    return all(abs(a - b) <= tolerance for a, b in zip(pixel, colour))


def rows_with(img: Image.Image, colour: tuple[int, int, int], tolerance: int = 40) -> list[int]:
    """The pixel rows (top to bottom) that hold at least one pixel near `colour`."""
    w, h = img.size
    px = img.load()
    return [y for y in range(h) if any(near(px[x, y], colour, tolerance) for x in range(w))]


def dominant_colour(img: Image.Image, exclude: list[tuple[int, int, int]] = (), minimum_saturation: int = 90) -> tuple[int, int, int]:
    """The most frequent clearly coloured pixel (bars), ignoring greys and the `exclude` colours (lines)."""
    counts: dict[tuple[int, int, int], int] = {}
    px = img.load()
    for y in range(img.height):
        for x in range(img.width):
            r, g, b = px[x, y]
            if max(r, g, b) - min(r, g, b) < minimum_saturation or any(near((r, g, b), e, 40) for e in exclude):
                continue
            counts[(r, g, b)] = counts.get((r, g, b), 0) + 1
    if not counts:
        raise AssertionError("no coloured pixel found in the chart picture")
    return max(counts, key=counts.get)


def gridline_rows(img: Image.Image, share: float = 0.45) -> list[int]:
    """Rows that are a faint horizontal rule: more than `share` of the width is light grey (not white) and nearly equal in r, g, b."""
    px = img.load()
    out = []
    for y in range(img.height):
        hit = 0
        for x in range(img.width):
            r, g, b = px[x, y]
            if 200 <= min(r, g, b) <= 250 and max(r, g, b) - min(r, g, b) <= 6:
                hit += 1
        if hit >= share * img.width:
            out.append(y)
    return out
