"""WCAG contrast helpers measured from rendered pixels (moved from tools/ui_contrast.py in UX1.3).

Qt is imported only inside the image functions.
"""

from __future__ import annotations

import numpy as np


def _linear(channel: float) -> float:
    value = channel / 255.0
    return value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4


def relative_luminance(rgb: tuple[int, int, int]) -> float:
    r, g, b = (_linear(float(channel)) for channel in rgb[:3])
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(rgb_a: tuple[int, int, int], rgb_b: tuple[int, int, int]) -> float:
    lum_a = relative_luminance(rgb_a)
    lum_b = relative_luminance(rgb_b)
    lighter, darker = max(lum_a, lum_b), min(lum_a, lum_b)
    return (lighter + 0.05) / (darker + 0.05)


def _unkey(key: int) -> tuple[int, int, int]:
    return (key >> 16) & 0xFF, (key >> 8) & 0xFF, key & 0xFF


def _hex(rgb: tuple[int, int, int]) -> str:
    return "#%02x%02x%02x" % rgb


def image_channels(qimage) -> np.ndarray:
    """Return the image as an H x W x 4 uint8 array in B, G, R, A order (Format_ARGB32 memory layout)."""
    from PySide6.QtGui import QImage

    argb = qimage.convertToFormat(QImage.Format.Format_ARGB32)
    width, height, stride = argb.width(), argb.height(), argb.bytesPerLine()
    raw = np.frombuffer(argb.constBits(), dtype=np.uint8, count=argb.sizeInBytes())
    return raw[: height * stride].reshape(height, stride)[:, : width * 4].reshape(height, width, 4).copy()


# A rule line (border, divider) is a crisp single-colour line along an edge of the crop; text never fills a whole edge.
_EDGE_RULE_SHARE = 0.8
_EDGE_PEEL_LIMIT = 3
# The text colour is the contrast that at least this many non-background pixels of the crop reach.
_MIN_INK_PIXELS = 3


def _peel_rule_edges(keys: np.ndarray, background_key: int) -> np.ndarray:
    """Return a boolean mask (H x W) of pixels that may count as text: the crop minus border/divider rule lines.

    An outer row or column of the crop is a rule when at least 80 % of its pixels are ONE non-background colour
    (a 1 px border or divider, crisp because it is not anti-aliased text). It is removed, and the next edge is checked
    (up to 3 rules deep, for double or inset borders). Only the crop's own edges are peeled, so text in the middle is
    never touched; the callers pass a tight crop, and this catches a border that still sits on its edge.
    """
    height, width = keys.shape
    keep = np.ones(keys.shape, dtype=bool)
    top, bottom, left, right = 0, height, 0, width
    for _ in range(_EDGE_PEEL_LIMIT):
        moved = False
        for side in ("top", "bottom", "left", "right"):
            if bottom - top < 3 or right - left < 3:
                break
            if side == "top":
                line = keys[top, left:right]
            elif side == "bottom":
                line = keys[bottom - 1, left:right]
            elif side == "left":
                line = keys[top:bottom, left]
            else:
                line = keys[top:bottom, right - 1]
            values, counts = np.unique(line, return_counts=True)
            index = int(np.argmax(counts))
            if int(values[index]) != background_key and counts[index] >= _EDGE_RULE_SHARE * line.size:
                moved = True
                if side == "top":
                    keep[top, :] = False
                    top += 1
                elif side == "bottom":
                    keep[bottom - 1, :] = False
                    bottom -= 1
                elif side == "left":
                    keep[:, left] = False
                    left += 1
                else:
                    keep[:, right - 1] = False
                    right -= 1
        if not moved:
            break
    return keep


def text_contrast_from_image(qimage, rect, text: str | None = None):
    """Return (ratio, bg_hex, fg_hex) for the text drawn in rect, measured from pixels.

    rect must be a tight crop of the text's painted extent (widget_ink and _drawn_rect in drive/snapshot.py), not the
    whole item box. Three rules keep the measurement honest:
    1. Background is the most frequent colour of the crop.
    2. Border and divider rule lines on the crop's edges are removed (_peel_rule_edges), so a 1 px border can never
       be read as text (faint text in a bordered box stays faint).
    3. The text colour is the contrast that at least 3 of the remaining non-background pixels reach (the 3rd most
       contrasting pixel). Thin text (9 to 12 px) is mostly 1 to 2 px anti-aliased strokes, so no single shade repeats
       and counting exact colours, or a share of the crop, finds no ink on a small glyph; three pixels are enough to
       be a stroke and not a stray pixel. The value is an actual pixel colour of the image, it never exceeds the most
       contrasting pixel, and anti-aliased pixels are blends of the text colour and the background, so faint text
       cannot measure as stronger than it is.
    Returns None for empty text, an empty rect, a flat rect, or fewer than 3 non-background pixels.
    """
    from PySide6.QtCore import QRect

    if text is not None and not str(text).strip():
        return None
    clipped = QRect(rect).intersected(QRect(0, 0, qimage.width(), qimage.height()))
    if clipped.isEmpty():
        return None
    pixels = image_channels(qimage.copy(clipped))
    rgb = pixels[:, :, [2, 1, 0]].astype(np.int64)
    keys = (rgb[:, :, 0] << 16) | (rgb[:, :, 1] << 8) | rgb[:, :, 2]
    values, counts = np.unique(keys, return_counts=True)
    background_key = int(values[int(np.argmax(counts))])
    background = _unkey(background_key)
    ink_keys = keys[(keys != background_key) & _peel_rule_edges(keys, background_key)]
    if ink_keys.size < _MIN_INK_PIXELS:
        return None
    ink_values, ink_counts = np.unique(ink_keys, return_counts=True)
    ratios = np.array([contrast_ratio(_unkey(int(value)), background) for value in ink_values.tolist()])
    order = np.argsort(-ratios, kind="stable")
    reached = np.cumsum(ink_counts[order])
    pick = int(order[int(np.searchsorted(reached, _MIN_INK_PIXELS))])
    return round(float(ratios[pick]), 3), _hex(background), _hex(_unkey(int(ink_values[pick])))
