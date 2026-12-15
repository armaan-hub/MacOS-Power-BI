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


SWATCH_MIN_SIDE = 4
SWATCH_MAX_SIDE = 12
SWATCH_FILL = 0.8
SWATCH_LABEL_GAP = 3
SWATCH_LABEL_WIDTH = 15
SWATCH_LABEL_INK = 6
LEGEND_MAJOR_SHARE = 0.02
TINT_MIN = 0.15
TINT_MAX = 0.7


def is_tint_of(colour: tuple[int, int, int], legend: tuple[int, int, int]) -> bool:
    """True when colour is legend blended with white at 15 to 70 %. An area chart draws its fill at about 24 % (area) or 50 % (area100)
    of the series colour, so (194, 223, 245) and (128, 188, 234) are the legend colour (0, 120, 212) on white. A tint of another hue is not a tint of this legend."""
    white = np.full(3, 255.0)
    key = np.array(legend, dtype=float) - white
    if not key.any():
        return False
    share = float(np.dot(np.array(colour, dtype=float) - white, key) / np.dot(key, key))
    if not TINT_MIN <= share <= TINT_MAX:
        return False
    return float(np.linalg.norm(np.array(colour, dtype=float) - (white + share * key))) < COLOUR_MERGE_DISTANCE


def _labelled(rgb: np.ndarray, x: int, y: int, width: int, height: int) -> bool:
    """A legend key has its series name beside it: neutral (grey, white or black) text ink within a few pixels to the
    right. A chart bar has no such label, so a tiny bar segment does not count as a swatch."""
    background = np.median(rgb.reshape(-1, 3).astype(np.int32), axis=0)
    window = crop(rgb, x + width + SWATCH_LABEL_GAP, y - 3, SWATCH_LABEL_WIDTH, height + 6).astype(np.int32)
    if window.size == 0:
        return False
    neutral = window.max(axis=2) - window.min(axis=2) <= 30
    far = np.abs(window - background).sum(axis=2) > 150
    return int((neutral & far).sum()) >= SWATCH_LABEL_INK


def swatches(rgb: np.ndarray, colour: tuple[int, int, int]) -> list[tuple[int, int, int, int]]:
    """Solid blocks of colour (x, y, w, h) that stand alone and have a series name beside them: a connected patch of
    colour, 4 to 12 px on each side, at least 80 % filled, with neutral label ink to its right (see _labelled).
    Chart bars, slices and areas are larger or touch other colours, so they are not swatches."""
    from collections import deque

    diff = rgb.astype(np.int32) - np.array(colour, dtype=np.int32)
    mask = (diff ** 2).sum(axis=2) < COLOUR_MERGE_DISTANCE ** 2
    seen = np.zeros(mask.shape, dtype=bool)
    found: list[tuple[int, int, int, int]] = []
    for y0, x0 in zip(*np.nonzero(mask)):
        if seen[y0, x0]:
            continue
        seen[y0, x0] = True
        queue = deque([(int(y0), int(x0))])
        ys: list[int] = []
        xs: list[int] = []
        while queue:
            y, x = queue.popleft()
            ys.append(y)
            xs.append(x)
            for ny, nx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
                if 0 <= ny < mask.shape[0] and 0 <= nx < mask.shape[1] and mask[ny, nx] and not seen[ny, nx]:
                    seen[ny, nx] = True
                    queue.append((ny, nx))
        height = max(ys) - min(ys) + 1
        width = max(xs) - min(xs) + 1
        if SWATCH_MIN_SIDE <= height <= SWATCH_MAX_SIDE and SWATCH_MIN_SIDE <= width <= SWATCH_MAX_SIDE \
                and len(ys) / (height * width) >= SWATCH_FILL \
                and _labelled(rgb, min(xs), min(ys), width, height):
            found.append((min(xs), min(ys), width, height))
    return found


def has_swatch(rgb: np.ndarray, colour: tuple[int, int, int]) -> bool:
    return bool(swatches(rgb, colour))


def any_swatch(rgb: np.ndarray, min_pixels: int = 20, limit: int = 200) -> bool:
    """True when some chromatic colour of the image forms a legend-sized swatch."""
    flat = rgb.reshape(-1, 3).astype(np.int32)
    spread = flat.max(axis=1) - flat.min(axis=1)
    chroma = flat[(spread >= 24) & (spread * 10 >= flat.max(axis=1))]
    if chroma.size == 0:
        return False
    colours, counts = np.unique(chroma, axis=0, return_counts=True)
    order = np.argsort(-counts)
    for index in order[:limit]:
        if counts[index] < min_pixels:
            break
        if has_swatch(rgb, tuple(int(v) for v in colours[index])):
            return True
    return False


def legend_missing(card: np.ndarray, plot: np.ndarray) -> list[str]:
    """The legend check of a chart card. Each major series colour of the plot (at least 2 % of its pixels) needs a
    legend swatch of that exact colour somewhere on the card. A plot with no major colour (a thin line) needs at
    least one legend swatch on the card. A plot fill that is a 30 to 70 % tint of a swatch's colour (see is_tint_of)
    matches that swatch. A card with no swatch at all has no legend."""
    major = series_colours(plot, LEGEND_MAJOR_SHARE)
    if not major:
        return [] if any_swatch(card) else ["no legend swatch on the card"]
    keys = [colour for colour in series_colours(card, 0.0) if has_swatch(card, colour)]
    return [str(colour) for colour in major
            if not has_swatch(card, colour) and not any(is_tint_of(colour, key) for key in keys)]
