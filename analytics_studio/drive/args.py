"""Read the --drive flags from the command line. Imports nothing from Qt and never imports the driver server."""

from __future__ import annotations

import os
from dataclasses import dataclass

PALETTES = ("dark", "light")


@dataclass(frozen=True)
class DriveOptions:
    socket: str | None
    palette: str | None


def parse_drive_args(argv: list[str]) -> DriveOptions | None:
    """Remove the drive flags from argv in place. Return the options only when --drive is present."""
    enabled = False
    socket = None
    palette = None
    # UX29.A2 (OI-756): the environment form is for a driven app build that may not know the flags
    owner = os.environ.pop("STUDIO_DRIVE_OWNER", None)
    idle = os.environ.pop("STUDIO_DRIVE_IDLE", None)
    kept = argv[:1]
    rest = argv[1:]
    index = 0
    while index < len(rest):
        arg = rest[index]
        if arg == "--drive":
            enabled = True
        elif arg in ("--drive-socket", "--drive-palette", "--drive-owner", "--drive-idle") and index + 1 < len(rest):
            index += 1
            if arg == "--drive-socket":
                socket = rest[index]
            elif arg == "--drive-palette":
                palette = rest[index]
            elif arg == "--drive-owner":
                owner = rest[index]
            else:
                idle = rest[index]
        else:
            kept.append(arg)
        index += 1
    argv[:] = kept
    if not enabled:
        return None
    if palette is not None and palette not in PALETTES:
        raise ValueError(f"--drive-palette must be dark or light, not {palette!r}")
    from analytics_studio.drive import trace, watch

    watch.start(int(owner) if owner else None, float(idle) if idle else None)  # before anything that could hang

    trace.install()  # UX12.1: does nothing without STUDIO_DRIVE_TRACE; must run before the controller is made
    return DriveOptions(socket=socket, palette=palette)
