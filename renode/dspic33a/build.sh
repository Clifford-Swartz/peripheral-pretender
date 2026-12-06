#!/usr/bin/env bash
# Reproducible build script for Microchip dsPIC33A (33Axxx) native tlib CPU core
# (translate-dspic33a-le.so) against Renode v1.17.0 pins:
#   - renode-infrastructure: 066a7f13c052215632d469c995c89aea37c573b1
#   - tlib:                  167decf9129758829762e582939128c0694e90d6
#
# Usage (from MSYS2 UCRT64 shell on Windows, or Linux/macOS):
#   renode/dspic33a/build.sh [--install RENODE_DIR] [SCRATCH_DIR]
#
# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
set -euo pipefail

INFRA_COMMIT=066a7f13c052215632d469c995c89aea37c573b1
TLIB_COMMIT=167decf9129758829762e582939128c0694e90d6

INSTALL=
while [ $# -gt 0 ]; do
    case "$1" in
        --install) INSTALL=${2:?--install needs a Renode folder}; shift 2 ;;
        *) break ;;
    esac
done

HERE=$(cd "$(dirname "$0")" && pwd)
DEST=${1:-/e/pp-wt/r-dspic33a-scratch}
INFRA=$DEST/infrastructure
TLIB=$INFRA/src/Emulator/Cores/tlib
OUT=$DEST/build-dspic33a

INFRA_URL=${INFRA_URL:-https://github.com/renode/renode-infrastructure.git}
TLIB_URL=${TLIB_URL:-https://github.com/antmicro/tlib.git}
SOFTFLOAT_URL=${SOFTFLOAT_URL:-https://github.com/antmicro/berkeley-softfloat-3.git}

if [ ! -d "$INFRA/.git" ]; then
    mkdir -p "$DEST"
    git -c core.autocrlf=false clone --filter=blob:none --no-checkout "$INFRA_URL" "$INFRA"
    git -C "$INFRA" config core.autocrlf false
    git -C "$INFRA" sparse-checkout set --cone src/Emulator/Cores
    git -C "$INFRA" switch -C pp/dspic33a "$INFRA_COMMIT"
fi

if [ ! -d "$TLIB/.git" ]; then
    rm -rf "$TLIB"
    git -c core.autocrlf=false clone --no-checkout "$TLIB_URL" "$TLIB"
    git -C "$TLIB" config core.autocrlf false
    git -C "$TLIB" switch -C pp/dspic33a "$TLIB_COMMIT"
    git -C "$TLIB" -c protocol.file.allow=always \
        -c submodule.softfloat-3.url="$SOFTFLOAT_URL" \
        submodule update --init softfloat-3
fi

mkdir -p "$TLIB/arch/dspic33a" "$INFRA/src/Emulator/Cores/renode/arch/dspic33a"
cp "$HERE/tlib/arch/dspic33a/"*.{c,h} "$TLIB/arch/dspic33a/"
cp "$HERE/infrastructure/src/Emulator/Cores/renode/arch/dspic33a/renode_dspic33a_callbacks.c" \
   "$INFRA/src/Emulator/Cores/renode/arch/dspic33a/"

if [ -n "${MSYSTEM:-}" ]; then
    generator="MinGW Makefiles"
    cores_dir=$(cygpath -m "$INFRA/src/Emulator/Cores")
else
    generator="Unix Makefiles"
    cores_dir=$INFRA/src/Emulator/Cores
fi

mkdir -p "$OUT"
(cd "$OUT" &&
    cmake -G "$generator" -DTARGET_ARCH=dspic33a -DTARGET_WORD_SIZE=32 \
        -DCMAKE_BUILD_TYPE=Release -DHOST_ARCH=i386 "$cores_dir" &&
    cmake --build . -j"${JOBS:-4}")

mkdir -p "$HERE/build"
cp "$OUT/tlib/translate-dspic33a-le.so" "$HERE/build/translate-dspic33a-le.so"
echo "Built: $HERE/build/translate-dspic33a-le.so"

if [ -n "$INSTALL" ]; then
    lib=$(ls -d "$INSTALL"/platform-lib/*/ 2>/dev/null | head -1)
    cp "$HERE/build/translate-dspic33a-le.so" "$lib"
    echo "Installed into: ${lib}translate-dspic33a-le.so"
fi
