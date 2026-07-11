#!/usr/bin/env bash
#
# Build the pyrealsense2 Python binding from source on macOS (Apple Silicon or
# Intel). Intel does not ship a macOS wheel, so this is the supported path.
#
# What it does:
#   1. installs build deps via Homebrew (cmake, libusb, pkgconf)
#   2. clones IntelRealSense/librealsense
#   3. builds it with the Python wrapper against your ACTIVE virtualenv
#   4. tells you how to put pyrealsense2 on PYTHONPATH
#
# Prerequisites:
#   - Xcode Command Line Tools:  xcode-select --install
#   - An ACTIVATED Python 3.12 venv:  python3.12 -m venv .venv && source .venv/bin/activate
#
# Usage:
#   source .venv/bin/activate
#   bash scripts/build_pyrealsense2_macos.sh
#
set -euo pipefail

if [[ -z "${VIRTUAL_ENV:-}" ]]; then
  echo "ERROR: activate your Python 3.12 venv first (source .venv/bin/activate)." >&2
  exit 1
fi

PYBIN="$(command -v python)"
echo "Building against: $PYBIN ($("$PYBIN" --version))"

echo "==> Installing build dependencies via Homebrew"
brew install cmake libusb pkgconf

WORKDIR="${WORKDIR:-$HOME/src}"
mkdir -p "$WORKDIR"
cd "$WORKDIR"

if [[ ! -d librealsense ]]; then
  echo "==> Cloning librealsense"
  git clone --depth 1 https://github.com/IntelRealSense/librealsense.git
fi
cd librealsense
mkdir -p build && cd build

echo "==> Configuring (CMake)"
# FORCE_RSUSB_BACKEND is the recommended USB backend on macOS.
cmake .. \
  -DBUILD_PYTHON_BINDINGS=true \
  -DPYTHON_EXECUTABLE="$PYBIN" \
  -DFORCE_RSUSB_BACKEND=true \
  -DBUILD_EXAMPLES=false \
  -DBUILD_GRAPHICAL_EXAMPLES=false \
  -DBUILD_WITH_OPENMP=false \
  -DCMAKE_BUILD_TYPE=Release

echo "==> Compiling (this takes several minutes)"
make -j"$(sysctl -n hw.ncpu)"

# The compiled module lands in build/Release (wrappers/python holds only CMake files).
PYWRAP="$PWD/Release"
echo
echo "==> Build complete."
echo "The pyrealsense2 module is in: $PYWRAP"
echo
echo "Make it importable in your venv (either option works):"
echo "  A) export PYTHONPATH=\"$PYWRAP:\$PYTHONPATH\""
echo "  B) echo \"$PYWRAP\" > \"\$VIRTUAL_ENV/lib/python3.12/site-packages/pyrealsense2.pth\""
echo
echo "Verify:  python -c 'import pyrealsense2 as rs; print(rs.__version__)'"
