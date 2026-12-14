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
APP_PATH="${PKG_OUT}/Analytics Studio.app"
STAGING_DIR="${PKG_OUT}/dmg-staging"
ARCH="$(uname -m)"
DMG_PATH="${PKG_OUT}/Analytics-Studio-0.1.0-${ARCH}.dmg"
SPEC_PATH="${REPO_ROOT}/packaging/analytics_studio.spec"

if [[ ! -d "${PKG_VENV}" ]]; then
    "${PYTHON_BIN}" -m venv "${PKG_VENV}"
fi

"${PKG_VENV}/bin/python" -m pip install -r "${REPO_ROOT}/requirements.txt" pyinstaller numpy==2.4.4

mkdir -p "${PKG_OUT}" "${WORK_DIR}"

"${PKG_VENV}/bin/pyinstaller" \
    --noconfirm \
    --clean \
    --distpath "${PKG_OUT}" \
    --workpath "${WORK_DIR}" \
    "${SPEC_PATH}"

codesign --force --deep -s - "${APP_PATH}"
codesign --verify --deep "${APP_PATH}"

SMOKE_OUTPUT="$(QT_QPA_PLATFORM=offscreen "${APP_PATH}/Contents/MacOS/Analytics Studio" --smoke-test 2>&1)" || { printf '%s\n' "${SMOKE_OUTPUT}"; exit 1; }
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
ditto "${APP_PATH}" "${STAGING_DIR}/Analytics Studio.app"
ln -s /Applications "${STAGING_DIR}/Applications"

hdiutil create \
    -volname "Analytics Studio" \
    -srcfolder "${STAGING_DIR}" \
    -ov \
    -format UDZO \
    "${DMG_PATH}"

rm -rf "${STAGING_DIR}"
hdiutil verify "${DMG_PATH}"

echo "Built app: ${APP_PATH}"
echo "Built dmg: ${DMG_PATH}"
