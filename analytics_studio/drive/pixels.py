"""Pixel helpers for the journey runner: downscaled baselines, pixel diffs, series colours and legend checks (UX1.5).

Works on H x W x 3 uint8 RGB arrays. Images come from QImage through contrast.image_channels, so the runner needs
PySide6 but no imaging library.
"""

from __future__ import annotations

import numpy as np

from analytics_studio.drive.contrast import image_channels

BASELINE_MAX_WIDTH = 480
DIFF_CHANNEL_THRESHOLD = 24
COLOUR_MERGE_DISTANCE = 30
MIN_COLOUR_SHARE = 0.005


def downscale(qimage, max_width: int = BASELINE_MAX_WIDTH):
    from PySide6.QtCore import Qt

    if qimage.width() <= max_width:
        return qimage
    return qimage.scaledToWidth(max_width, Qt.TransformationMode.SmoothTransformation)


def to_rgb(qimage) -> np.ndarray:
    return image_channels(qimage)[:, :, [2, 1, 0]].copy()


def diff_mask(a: np.ndarray, b: np.ndarray, threshold: int = DIFF_CHANNEL_THRESHOLD) -> np.ndarray | None:
    """Boolean H x W mask of pixels whose largest channel difference is above threshold; None when sizes differ."""
    if a.shape != b.shape:
        return None
    return np.max(np.abs(a.astype(np.int16) - b.astype(np.int16)), axis=2) > threshold


def diff_fraction(a: np.ndarray, b: np.ndarray, threshold: int = DIFF_CHANNEL_THRESHOLD) -> float:
    """Share of differing pixels. A size change counts as 1.0 (every pixel differs)."""
    mask = diff_mask(a, b, threshold)
    if mask is None:
        return 1.0
    return float(mask.mean()) if mask.size else 0.0


def diff_overlay(b: np.ndarray, mask: np.ndarray | None) -> np.ndarray:
    """The new image in grey with the changed pixels painted red (for the __diff.png review)."""
    grey = b.astype(np.float32).mean(axis=2).astype(np.uint8)
    out = np.stack([grey, grey, grey], axis=2)
    if mask is not None:
        out[mask] = (255, 0, 0)
    return out


def background_key(rgb: np.ndarray) -> np.ndarray:
    quant = (rgb.astype(np.int32) // 8).reshape(-1, 3)
    keys = quant[:, 0] * 1024 + quant[:, 1] * 32 + quant[:, 2]
    values, counts = np.unique(keys, return_counts=True)
    return values[int(np.argmax(counts))]


def ink_fraction(rgb: np.ndarray) -> float:
    """Share of pixels that differ from the most common colour of the region (the marks drawn on it)."""
    if rgb.size == 0:
        return 0.0
    quant = rgb.astype(np.int32) // 8
    keys = quant[..., 0] * 1024 + quant[..., 1] * 32 + quant[..., 2]
    return float(np.mean(keys != background_key(rgb)))


def series_colours(rgb: np.ndarray, min_share: float = MIN_COLOUR_SHARE) -> list[tuple[int, int, int]]:
    """Representative chromatic colours that cover at least min_share of the region, merged when close."""
    if rgb.size == 0:
        return []
    flat = rgb.reshape(-1, 3).astype(np.int32)
    spread = flat.max(axis=1) - flat.min(axis=1)
    chroma = flat[(spread >= 24) & (spread * 10 >= flat.max(axis=1))]
    if chroma.size == 0:
        return []
    colours, counts = np.unique(chroma, axis=0, return_counts=True)
    clusters: list[list] = []
    for colour, count in sorted(zip(colours.tolist(), counts.tolist()), key=lambda pair: -pair[1]):
        for cluster in clusters:
            if sum((a - b) ** 2 for a, b in zip(colour, cluster[0])) < COLOUR_MERGE_DISTANCE ** 2:
                cluster[1] += count
                break
        else:
            clusters.append([colour, count])
    floor = min_share * flat.shape[0]
    return [tuple(colour) for colour, count in clusters if count >= floor]


def colour_present(rgb: np.ndarray, colour: tuple[int, int, int], min_pixels: int = 8) -> bool:
    """True when at least min_pixels pixels of rgb lie within COLOUR_MERGE_DISTANCE of colour."""
    if rgb.size == 0:
        return False
    diff = rgb.astype(np.int32) - np.array(colour, dtype=np.int32)
    close = (diff ** 2).sum(axis=2) < COLOUR_MERGE_DISTANCE ** 2
    return int(close.sum()) >= min_pixels


def crop(rgb: np.ndarray, x: int, y: int, width: int, height: int) -> np.ndarray:
    x0, y0 = max(0, x), max(0, y)
    return rgb[y0:y0 + max(0, height), x0:x0 + max(0, width)]
