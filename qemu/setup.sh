#!/usr/bin/env bash
# Recreate the pp-qemu fork next to this repo and build qemu-system-arm
# (build/), qemu-system-avr (build-avr/, the 8-bit AVR boards),
# qemu-system-mipsel (build-mips/, the PIC32 MIPS boards),
# qemu-system-pic16 (build-pic16/, the enhanced mid-range PIC16 boards),
# qemu-system-pic18 (build-pic18/, the PIC18 boards) and
# qemu-system-pic24 (build-pic24/, the PIC24 and dsPIC boards).
#
#   qemu/setup.sh [--no-build] [QEMU_DIR]      default: <repo>/../pp-qemu
#
# Environment: QEMU_URL (where to clone v11.1.2 from), JOBS (ninja -j).
#
# Clones upstream QEMU v11.1.2, creates branch pp/main, applies
# qemu/patches/*.patch with 'git am' (byte for byte: a few fork files have
# CRLF line endings and the patches carry them, hence --keep-cr), then,
# unless --no-build, configures an arm-softmmu build
# in build/, an avr-softmmu build in build-avr/, and mipsel, pic16, pic18 and
# pic24 builds in build-mips/, build-pic16/, build-pic18/ and build-pic24/,
# and runs ninja in each.  Works on Linux, macOS and MSYS2 UCRT64 (Windows).
# Re-running on an existing checkout skips the clone and the patches.
#
# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
set -euo pipefail

BUILD=1
if [ "${1:-}" = --no-build ]; then
    BUILD=0
    shift
fi
REPO=$(cd "$(dirname "$0")/.." && pwd)
QEMU_DIR=${1:-$(cd "$REPO/.." && pwd)/pp-qemu}
QEMU_URL=${QEMU_URL:-https://github.com/qemu/qemu.git}
QEMU_TAG=v11.1.2

case "$BUILD$QEMU_DIR" in
    1*[[:space:]]*)
        echo "error: QEMU's configure rejects paths with spaces: $QEMU_DIR" >&2
        echo "pass a path without spaces as the first argument" >&2
        exit 1 ;;
esac

if [ ! -d "$QEMU_DIR/.git" ]; then
    # The patches must reach git am as committed: a checkout that converted
    # their line endings (no .gitattributes, core.autocrlf on an old clone)
    # would add CRs that --keep-cr then writes into the sources.
    if git -C "$REPO" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
        bad=$(git -C "$REPO" ls-files --eol -- qemu/patches | awk '
            { i = substr($1, 3); w = substr($2, 3) }
            w != "" && i != w { print $NF }')
        if [ -n "$bad" ]; then
            echo "error: these patches' line endings differ from git's:" >&2
            echo "$bad" >&2
            echo "check them out again: git -C '$REPO' checkout -- qemu/patches" >&2
            exit 1
        fi
    fi
    git -c core.autocrlf=false clone --branch "$QEMU_TAG" --depth 1 \
        "$QEMU_URL" "$QEMU_DIR"
    git -C "$QEMU_DIR" config core.autocrlf false
    git -C "$QEMU_DIR" switch -c pp/main
    if ! git -C "$QEMU_DIR" config user.email >/dev/null; then
        git -C "$QEMU_DIR" config user.name "Peripheral Pretender setup"
        git -C "$QEMU_DIR" config user.email "pp-setup@localhost"
    fi
    # Byte for byte, whatever the user's git config says: keep the CRs the
    # patches carry, take whitespace as it is, do not sign
    git -C "$QEMU_DIR" -c core.autocrlf=false -c apply.whitespace=nowarn \
        -c commit.gpgsign=false \
        am --keep-cr --whitespace=nowarn "$REPO"/qemu/patches/*.patch
else
    echo "using existing checkout $QEMU_DIR ($(git -C "$QEMU_DIR" log --oneline -1))"
fi
if [ "$BUILD" = 0 ]; then
    echo "patched $QEMU_DIR ($(git -C "$QEMU_DIR" log --oneline -1)), not built"
    exit 0
fi

# arm-softmmu needs libfdt; use the system library when present.
if pkg-config --exists libfdt 2>/dev/null; then fdt=system; else fdt=internal; fi

mkdir -p "$QEMU_DIR/build"
cd "$QEMU_DIR/build"
if [ ! -f build.ninja ]; then
    ../configure \
        --target-list=arm-softmmu \
        --without-default-features \
        --enable-fdt="$fdt" \
        --disable-docs \
        --disable-werror
fi
ninja ${JOBS:+-j "$JOBS"}

exe=qemu-system-arm
[ -f qemu-system-arm.exe ] && exe=qemu-system-arm.exe
echo
"./$exe" -M help | grep -i pic32cm || {
    echo "error: pic32cm-jh01-cpro machine missing from the build" >&2
    exit 1
}
echo "built $QEMU_DIR/build/$exe"

# 8-bit AVR boards (avr64ea48-cnano) run on qemu-system-avr: tools.pp picks
# the binary from the ELF ($PP_QEMU_AVR, or build-avr/ beside $PP_QEMU).
mkdir -p "$QEMU_DIR/build-avr"
cd "$QEMU_DIR/build-avr"
if [ ! -f build.ninja ]; then
    ../configure         --target-list=avr-softmmu         --without-default-features         --disable-docs         --disable-werror
fi
ninja ${JOBS:+-j "$JOBS"}
exe=qemu-system-avr
[ -f qemu-system-avr.exe ] && exe=qemu-system-avr.exe
"./$exe" -M help | grep -i avr64ea48 || {
    echo "error: avr64ea48-cnano machine missing from the build" >&2
    exit 1
}
echo "built $QEMU_DIR/build-avr/$exe"

# PIC32 MIPS boards (pic32m-kit) run on qemu-system-mipsel: tools.pp picks the
# binary from the ELF ($PP_QEMU_MIPS, or build-mips/ beside $PP_QEMU).
mkdir -p "$QEMU_DIR/build-mips"
cd "$QEMU_DIR/build-mips"
if [ ! -f build.ninja ]; then
    ../configure --target-list=mipsel-softmmu --without-default-features         --disable-docs --disable-werror
fi
ninja ${JOBS:+-j "$JOBS"}
exe=qemu-system-mipsel
[ -f qemu-system-mipsel.exe ] && exe=qemu-system-mipsel.exe
"./$exe" -M help | grep -i pic32m-kit || {
    echo "error: pic32m-kit machine missing from the build" >&2
    exit 1
}
echo "built $QEMU_DIR/build-mips/$exe"

# Enhanced mid-range PIC16 boards (the pic16-kit machine) run on
# qemu-system-pic16 ($PP_QEMU_PIC16, or build-pic16/ beside $PP_QEMU).
mkdir -p "$QEMU_DIR/build-pic16"
cd "$QEMU_DIR/build-pic16"
if [ ! -f build.ninja ]; then
    ../configure --target-list=pic16-softmmu --without-default-features         --disable-docs --disable-werror
fi
ninja ${JOBS:+-j "$JOBS"}
exe=qemu-system-pic16
[ -f qemu-system-pic16.exe ] && exe=qemu-system-pic16.exe
"./$exe" -M help | grep -i pic16-kit || {
    echo "error: pic16-kit machine missing from the build" >&2
    exit 1
}
echo "built $QEMU_DIR/build-pic16/$exe"

# PIC18 boards (the pic18-kit machine: DM164150 and the other PIC18 kits) run
# on qemu-system-pic18: tools.pp picks the binary from the ELF
# ($PP_QEMU_PIC18, or build-pic18/ beside $PP_QEMU).
mkdir -p "$QEMU_DIR/build-pic18"
cd "$QEMU_DIR/build-pic18"
if [ ! -f build.ninja ]; then
    ../configure         --target-list=pic18-softmmu         --without-default-features         --disable-docs         --disable-werror
fi
ninja ${JOBS:+-j "$JOBS"}
exe=qemu-system-pic18
[ -f qemu-system-pic18.exe ] && exe=qemu-system-pic18.exe
"./$exe" -M help | grep -i pic18-kit || {
    echo "error: pic18-kit machine missing from the build" >&2
    exit 1
}
echo "built $QEMU_DIR/build-pic18/$exe"

# PIC24 and dsPIC boards (pic24-kit) run on qemu-system-pic24 ($PP_QEMU_PIC24,
# or build-pic24/ beside $PP_QEMU).
mkdir -p "$QEMU_DIR/build-pic24"
cd "$QEMU_DIR/build-pic24"
if [ ! -f build.ninja ]; then
    ../configure --target-list=pic24-softmmu --without-default-features         --disable-docs --disable-werror
fi
ninja ${JOBS:+-j "$JOBS"}
exe=qemu-system-pic24
[ -f qemu-system-pic24.exe ] && exe=qemu-system-pic24.exe
"./$exe" -M help | grep -i pic24-kit || {
    echo "error: pic24-kit machine missing from the build" >&2
    exit 1
}
echo "built $QEMU_DIR/build-pic24/$exe"
