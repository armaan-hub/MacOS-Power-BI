"""Render an SVG icon to a square PNG using PySide6 (QSvgRenderer + QImage)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer


def render_svg_to_png(svg_path: Path, png_path: Path, size: int) -> None:
    """Render *svg_path* into a *size* x *size* transparent ARGB32 PNG at *png_path*."""
    if size <= 0:
        raise ValueError(f"Icon size must be positive, got {size}")
    if not svg_path.is_file():
        raise FileNotFoundError(f"SVG file not found: {svg_path}")

    renderer = QSvgRenderer(str(svg_path))
    if not renderer.isValid():
        raise RuntimeError(f"Invalid SVG file: {svg_path}")

    image = QImage(size, size, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)

    painter = QPainter(image)
    try:
        renderer.render(painter)
    finally:
        painter.end()

    png_path.parent.mkdir(parents=True, exist_ok=True)
    if not image.save(str(png_path), "PNG"):
        raise RuntimeError(f"Failed to save PNG to {png_path}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Render an SVG icon to a square PNG.")
    parser.add_argument("svg_path", type=Path, help="Input SVG path")
    parser.add_argument("png_path", type=Path, help="Output PNG path")
    parser.add_argument("--size", type=int, default=256, help="Square output size in pixels (default: 256)")
    args = parser.parse_args(argv)

    app = QGuiApplication.instance() or QGuiApplication([sys.argv[0]])
    render_svg_to_png(args.svg_path, args.png_path, args.size)
    del app
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
