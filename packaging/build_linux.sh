#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

PKG_VENV="${PKG_VENV:-./.pkgvenv}"
PKG_OUT="${PKG_OUT:-./dist-pkg}"
PYTHON_BIN="${PYTHON_BIN:-python3}"

if ! command -v "${PYTHON_BIN}" >/dev/null 2>&1; then
    echo "Error: PYTHON_BIN (${PYTHON_BIN}) not found; Python 3.14 is required." >&2
    exit 1
fi
PY_VERSION="$("${PYTHON_BIN}" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
if [[ "${PY_VERSION}" != "3.14" ]]; then
    echo "Error: PYTHON_BIN (${PYTHON_BIN}) must be Python 3.14, got ${PY_VERSION}." >&2
    exit 1
fi

if [[ "${PKG_VENV}" != /* ]]; then
    PKG_VENV="${REPO_ROOT}/${PKG_VENV#./}"
fi
if [[ "${PKG_OUT}" != /* ]]; then
    PKG_OUT="${REPO_ROOT}/${PKG_OUT#./}"
fi

WORK_DIR="${PKG_OUT}/work"
RAW_ONEDIR="${PKG_OUT}/Analytics Studio"
ONEDIR_PATH="${PKG_OUT}/analytics-studio"
APP_BIN="${ONEDIR_PATH}/analytics-studio"
STAGING_DIR="${PKG_OUT}/tar-staging"
APPDIR="${PKG_OUT}/AnalyticsStudio.AppDir"
ARCH="$(uname -m)"
TAR_PATH="${PKG_OUT}/analytics-studio-0.1.0-linux-${ARCH}.tar.gz"
APPIMAGE_PATH="${PKG_OUT}/analytics-studio-0.1.0-linux-${ARCH}.AppImage"
SPEC_PATH="${REPO_ROOT}/packaging/analytics_studio.spec"
ICON_SVG="${REPO_ROOT}/packaging/icons/analytics-studio.svg"

if [[ ! -d "${PKG_VENV}" ]]; then
    "${PYTHON_BIN}" -m venv "${PKG_VENV}"
fi

"${PKG_VENV}/bin/python" -m pip install -r "${REPO_ROOT}/requirements.txt" pyinstaller

mkdir -p "${PKG_OUT}" "${WORK_DIR}"

"${PKG_VENV}/bin/pyinstaller" \
    --noconfirm \
    --clean \
    --distpath "${PKG_OUT}" \
    --workpath "${WORK_DIR}" \
    "${SPEC_PATH}"

rm -rf "${ONEDIR_PATH}"
mv "${RAW_ONEDIR}" "${ONEDIR_PATH}"

SMOKE_OUTPUT="$(QT_QPA_PLATFORM=offscreen "${APP_BIN}" --smoke-test 2>&1)" || {
    printf '%s\n' "${SMOKE_OUTPUT}" >&2
    exit 1
}
printf '%s\n' "${SMOKE_OUTPUT}"

if ! grep -q "SMOKE ENGINE " <<<"${SMOKE_OUTPUT}"; then
    echo "Missing SMOKE ENGINE line in frozen smoke output" >&2
    exit 1
fi
if ! grep -q "SMOKE OK " <<<"${SMOKE_OUTPUT}"; then
    echo "Missing SMOKE OK line in frozen smoke output" >&2
    exit 1
fi

rm -rf "${STAGING_DIR}"
mkdir -p "${STAGING_DIR}"
cp -a "${ONEDIR_PATH}" "${STAGING_DIR}/analytics-studio"

QT_QPA_PLATFORM=offscreen "${PKG_VENV}/bin/python" \
    "${REPO_ROOT}/packaging/render_icon.py" \
    "${ICON_SVG}" \
    "${STAGING_DIR}/analytics-studio.png" \
    --size 256

cat > "${STAGING_DIR}/analytics-studio.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=Analytics Studio
Comment=Native desktop analytics authoring application
Exec=analytics-studio %f
Icon=analytics-studio
Terminal=false
Categories=Office;
MimeType=application/x-analytics-studio;
EOF

cat > "${STAGING_DIR}/INSTALL.txt" <<'EOF'
Analytics Studio 0.1.0 (Linux)
==============================

System requirement:
  Prebuilt tar.gz and AppImage artifacts built on Ubuntu 24.04 require
  glibc 2.39 or newer (Debian 13 / Ubuntu 24.04 or later).

Unpack:
  tar -xzf analytics-studio-0.1.0-linux-<arch>.tar.gz

Run directly:
  ./analytics-studio/analytics-studio

Required runtime packages (Debian / Ubuntu):
  sudo apt-get install -y \
    libgl1 libegl1 libxkbcommon0 libxkbcommon-x11-0 libdbus-1-3 \
    libfontconfig1 libglib2.0-0 libx11-6 libx11-xcb1 libxcb1 \
    libfreetype6 libnss3

Optional desktop integration (current user):
  mkdir -p ~/.local/bin ~/.local/share/applications ~/.local/share/icons/hicolor/256x256/apps
  ln -sf "$(pwd)/analytics-studio/analytics-studio" ~/.local/bin/analytics-studio
  cp analytics-studio.png ~/.local/share/icons/hicolor/256x256/apps/analytics-studio.png
  cp analytics-studio.desktop ~/.local/share/applications/analytics-studio.desktop
EOF

tar --owner=0 --group=0 --numeric-owner -C "${STAGING_DIR}" -czf "${TAR_PATH}" \
    analytics-studio \
    analytics-studio.desktop \
    analytics-studio.png \
    INSTALL.txt

echo "Built tar.gz: ${TAR_PATH}"

verify_sha256() {
    local file_path="$1"
    local expected="$2"
    local actual
    actual="$("${PKG_VENV}/bin/python" - "${file_path}" <<'PY'
import hashlib
import sys

h = hashlib.sha256()
with open(sys.argv[1], "rb") as f:
    while chunk := f.read(65536):
        h.update(chunk)
print(h.hexdigest())
PY
)" || return 1
    if [[ "${actual}" != "${expected}" ]]; then
        echo "Skipping AppImage: appimagetool SHA256 mismatch (expected ${expected}, got ${actual})." >&2
        return 1
    fi
}

build_appimage() {
    local appimagetool_version="1.9.1"
    local expected_sha256=""
    case "${ARCH}" in
        x86_64)
            expected_sha256="ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0"
            ;;
        aarch64)
            expected_sha256="f0837e7448a0c1e4e650a93bb3e85802546e60654ef287576f46c71c126a9158"
            ;;
        *)
            echo "Skipping AppImage: no pinned appimagetool SHA256 for architecture ${ARCH}." >&2
            return 1
            ;;
    esac

    local tool_url="https://github.com/AppImage/appimagetool/releases/download/${appimagetool_version}/appimagetool-${ARCH}.AppImage"
    local tool_bin="${WORK_DIR}/appimagetool-${appimagetool_version}-${ARCH}.AppImage"
    local tool_part="${tool_bin}.part"

    rm -rf "${APPDIR}"
    mkdir -p \
        "${APPDIR}/usr/lib" \
        "${APPDIR}/usr/share/applications" \
        "${APPDIR}/usr/share/icons/hicolor/256x256/apps"

    cp -a "${ONEDIR_PATH}" "${APPDIR}/usr/lib/analytics-studio"
    cp "${STAGING_DIR}/analytics-studio.desktop" "${APPDIR}/analytics-studio.desktop"
    cp "${STAGING_DIR}/analytics-studio.desktop" "${APPDIR}/usr/share/applications/analytics-studio.desktop"
    cp "${STAGING_DIR}/analytics-studio.png" "${APPDIR}/analytics-studio.png"
    cp "${STAGING_DIR}/analytics-studio.png" "${APPDIR}/.DirIcon"
    cp "${STAGING_DIR}/analytics-studio.png" "${APPDIR}/usr/share/icons/hicolor/256x256/apps/analytics-studio.png"

    cat > "${APPDIR}/AppRun" <<'EOF'
#!/bin/sh
HERE="$(dirname "$(readlink -f "$0")")"
exec "$HERE/usr/lib/analytics-studio/analytics-studio" "$@"
EOF
    chmod +x "${APPDIR}/AppRun"

    if [[ ! -x "${tool_bin}" ]]; then
        rm -f "${tool_part}"
        echo "Downloading appimagetool ${appimagetool_version} from ${tool_url}..."
        if ! "${PKG_VENV}/bin/python" - "${tool_url}" "${tool_part}" <<'PY'
import sys
import urllib.request

url, dst = sys.argv[1], sys.argv[2]
req = urllib.request.Request(url, headers={"User-Agent": "analytics-studio-build"})
with urllib.request.urlopen(req, timeout=120) as resp, open(dst, "wb") as out:
    out.write(resp.read())
PY
        then
            rm -f "${tool_part}"
            echo "Skipping AppImage: failed to download appimagetool from ${tool_url}." >&2
            return 1
        fi

        if ! verify_sha256 "${tool_part}" "${expected_sha256}"; then
            rm -f "${tool_part}"
            return 1
        fi

        mv "${tool_part}" "${tool_bin}"
        chmod +x "${tool_bin}"
    elif ! verify_sha256 "${tool_bin}" "${expected_sha256}"; then
        rm -f "${tool_bin}"
        return 1
    fi

    # Note: appimagetool still fetches its AppImage runtime at build time
    # (accepted risk, noted in packaging/README.md).
    ARCH="${ARCH}" "${tool_bin}" --appimage-extract-and-run "${APPDIR}" "${APPIMAGE_PATH}"
}

if build_appimage; then
    echo "Built AppImage: ${APPIMAGE_PATH}"
else
    echo "Warning: AppImage build failed (keeping ${TAR_PATH})." >&2
    rm -f "${APPIMAGE_PATH}"
fi

rm -rf "${STAGING_DIR}" "${APPDIR}"
