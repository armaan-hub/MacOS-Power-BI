# Packaging Analytics Studio

This directory contains the PyInstaller spec, icon renderer, and build scripts for packaging Analytics Studio as a standalone macOS `.app`/`.dmg` and a Linux onedir `.tar.gz` (plus best-effort `.AppImage`).

## macOS (`Analytics Studio.app` and `.dmg`)

### Build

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

### Output

Inside `$PKG_OUT`:
- `Analytics Studio.app`: standalone windowed macOS app bundle (ad-hoc signed, smoke-tested in offscreen Qt).
- `Analytics-Studio-0.1.0-<arch>.dmg`: compressed UDZO disk image containing `Analytics Studio.app` and an `Applications` symlink.

### Limitations

- **Ad-hoc signed only (not notarized):** Gatekeeper will warn on first launch from a downloaded/copied DMG. Open `Analytics Studio.app` by right-clicking (or Control-clicking) it in Applications and choosing **Open**, then confirming **Open**.
- **Architecture-specific:** Building on Apple Silicon (`arm64`) produces an `arm64`-only `.app` and `.dmg`.
- **No auto-update:** New releases require downloading and replacing `Analytics Studio.app`.

## Linux (`tar.gz` and AppImage)

### Build

From the repository root on Linux with Python 3.14:

```sh
bash packaging/build_linux.sh
```

By default, `PKG_VENV` defaults to `./.pkgvenv`, `PKG_OUT` defaults to `./dist-pkg`, and `PYTHON_BIN` defaults to `python3` (must be Python 3.14).

On Debian/Ubuntu build hosts, install the Qt runtime and build dependencies first:

```sh
sudo apt-get install -y \
  libgl1 libegl1 libxkbcommon0 libxkbcommon-x11-0 libdbus-1-3 \
  libfontconfig1 libglib2.0-0 libx11-6 libx11-xcb1 libxcb1 \
  libfreetype6 libnss3 unixodbc-dev gcc g++ binutils file
```

### Output

Inside `$PKG_OUT`:
- `analytics-studio/`: standalone PyInstaller onedir directory containing the `analytics-studio` executable (smoke-tested in offscreen Qt).
- `analytics-studio-0.1.0-linux-<arch>.tar.gz`: compressed archive containing `analytics-studio/`, `analytics-studio.desktop`, `analytics-studio.png` (256x256 icon rendered from `packaging/icons/analytics-studio.svg` via `packaging/render_icon.py`), and `INSTALL.txt`.
- `analytics-studio-0.1.0-linux-<arch>.AppImage`: best-effort AppImage built from the same onedir directory using `appimagetool --appimage-extract-and-run`.

### Runtime packages

Prebuilt `tar.gz` and `.AppImage` artifacts built on Ubuntu 24.04 require glibc 2.39 or newer (Debian 13 / Ubuntu 24.04 or later).

End-user Debian/Ubuntu systems (no Python or compiler required) need only the Qt/X11/GL runtime libraries:

```sh
sudo apt-get install -y \
  libgl1 libegl1 libxkbcommon0 libxkbcommon-x11-0 libdbus-1-3 \
  libfontconfig1 libglib2.0-0 libx11-6 libx11-xcb1 libxcb1 \
  libfreetype6 libnss3
```

### AppImage status

`packaging/build_linux.sh` downloads `appimagetool-<arch>.AppImage` from pinned release `1.9.1` of `AppImage/appimagetool`, verifies its SHA256 checksum before marking it executable, and runs it with `--appimage-extract-and-run` (so FUSE is not required in containers or CI). Note that `appimagetool` still fetches its AppImage runtime at build time (accepted risk). During L3 verification on `aarch64`, the AppImage was built in `python:3.14-slim` and run with `--appimage-extract-and-run --smoke-test` in a clean `debian:trixie-slim` container (exit code 0); `x86_64` has not been run locally. If downloading, checksum verification, or running `appimagetool` fails (for example, in an offline environment), the script keeps `analytics-studio-0.1.0-linux-<arch>.tar.gz`, prints a warning, and exits cleanly.
