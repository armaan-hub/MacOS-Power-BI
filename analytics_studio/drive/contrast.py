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


def text_contrast_from_image(qimage, rect, text: str | None = None):
    """Return (ratio, bg_hex, fg_hex) for the text drawn in rect, measured from pixels.

    Background is the most frequent colour. Anti-aliased text of 9 to 12 px has many shades, each covering a few
    pixels, and its ink core is only a handful of pixels, so a share of the whole rect (a large text box needs many
    edge shades to reach it) would measure the anti-aliasing edge, not the colour the user sees. The text colour is
    therefore the most contrasting colour present in the rect, so the ink core is measured. Anti-aliasing only lightens
    dark text on a light background, so the darkest shade is the ink. Returns None for empty text, an empty rect, or a
    flat rect.
    """
    from PySide6.QtCore import QRect

    if text is not None and not str(text).strip():
        return None
    clipped = QRect(rect).intersected(QRect(0, 0, qimage.width(), qimage.height()))
    if clipped.isEmpty():
        return None
    pixels = image_channels(qimage.copy(clipped))
    rgb = pixels[:, :, [2, 1, 0]].reshape(-1, 3).astype(np.int64)
    keys = (rgb[:, 0] << 16) | (rgb[:, 1] << 8) | rgb[:, 2]
    values, counts = np.unique(keys, return_counts=True)
    background_key = int(values[np.argmax(counts)])
    background = _unkey(background_key)
    ranked = []
    for value in values.tolist():
        if value == background_key:
            continue
        foreground = _unkey(value)
        ranked.append((contrast_ratio(foreground, background), value))
    if not ranked:
        return None
    ratio, value = max(ranked)
    return round(ratio, 3), _hex(background), _hex(_unkey(value))
