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

    Background is the most frequent colour. The text colour is the colour covering at least 2 % of the
    rect that has the largest contrast with the background, so anti-aliasing noise is ignored.
    Returns None for empty text, an empty rect, or when no colour covers 2 % (the text cannot be measured).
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
    threshold = 0.02 * keys.size
    best = None
    for value, count in zip(values.tolist(), counts.tolist()):
        if value == background_key or count < threshold:
            continue
        foreground = _unkey(value)
        ratio = contrast_ratio(foreground, background)
        if best is None or ratio > best[0]:
            best = (ratio, foreground)
    if best is None:
        return None
    return round(best[0], 3), _hex(background), _hex(best[1])
