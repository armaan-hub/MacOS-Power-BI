# macOS Packaging (`Analytics Studio.app` and `.dmg`)

This directory contains the PyInstaller spec and build script for packaging Analytics Studio as a standalone macOS `.app` bundle and `.dmg` disk image.

## Build

From the repository root:

```sh
bash packaging/build_mac.sh
```

By default:
- `PKG_VENV` defaults to `./.pkgvenv` (created if missing, with `requirements.txt` and `pyinstaller` installed).
- `PKG_OUT` defaults to `./dist-pkg`.
- `PYTHON_BIN` defaults to `python3` (must be Python 3.14).

The build uses the exact versions from `requirements.txt` and was built on Python 3.14.

To place the build venv and output outside the repository:

```sh
PKG_VENV=/path/to/pkgvenv PKG_OUT=/path/to/pkgbuild bash packaging/build_mac.sh
```

## Output

Inside `$PKG_OUT`:
- `Analytics Studio.app`: standalone windowed macOS app bundle (ad-hoc signed, smoke-tested in offscreen Qt).
- `Analytics-Studio-0.1.0-<arch>.dmg`: compressed UDZO disk image containing `Analytics Studio.app` and an `Applications` symlink.

## Limitations

- **Ad-hoc signed only (not notarized):** Gatekeeper will warn on first launch from a downloaded/copied DMG. Open `Analytics Studio.app` by right-clicking (or Control-clicking) it in Applications and choosing **Open**, then confirming **Open**.
- **Architecture-specific:** Building on Apple Silicon (`arm64`) produces an `arm64`-only `.app` and `.dmg`.
- **No auto-update:** New releases require downloading and replacing `Analytics Studio.app`.
