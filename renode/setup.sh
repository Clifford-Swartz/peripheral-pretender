#!/usr/bin/env bash
# Recreate Peripheral Pretender's Renode cores and build them: tlib and
# renode-infrastructure at the commits Renode v1.17.0 pins, plus the series
# in renode/patches and renode/dspic33a, then one tlib library per core
# (translate-<core>-le.so: avr, pic16, pic18, pic24, mips, dspic33a) for
# Renode's platform-lib.
#
#   renode/setup.sh [--no-build] [--install RENODE_DIR] [DEST]
#
#   DEST          default <repo>/../pp-renode; gets infrastructure/ (with
#                 tlib in src/Emulator/Cores/tlib), build/<core>/ and
#                 cores/ (the six libraries)
#   --no-build    clone and patch only
#   --install DIR copy the libraries into the Renode at DIR (its
#                 platform-lib/<rid>/, next to Renode's own translate-*.so)
#
# Environment: INFRA_URL, TLIB_URL (where to clone from; default GitHub),
# SOFTFLOAT_URL (tlib's softfloat-3 submodule), CORES (the cores to build,
# default all six), JOBS (make -j, default 4).
#
# Pins (renode/README.md says why): renode-infrastructure 066a7f13c, the
# commit Renode's tag v1.17.0 points src/Infrastructure at, and tlib
# 167decf9, the commit that one points src/Emulator/Cores/tlib at. Both
# get branch pp/main with the series applied by 'git am --keep-cr' (byte
# for byte, as qemu/setup.sh), then Infrastructure records tlib's pp/main
# as its tlib. Re-running on an existing DEST skips the clone and patches.
# Builds as Renode's build.sh does: CMake on the Cores project, MinGW
# Makefiles and the UCRT64 gcc under MSYS2 (Windows), Unix Makefiles
# elsewhere. Peripheral Pretender: never submit any of this upstream.
#
# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
set -euo pipefail

INFRA_COMMIT=066a7f13c052215632d469c995c89aea37c573b1
TLIB_COMMIT=167decf9129758829762e582939128c0694e90d6
ALL_CORES="avr pic16 pic18 pic24 mips dspic33a"

BUILD=1
INSTALL=
while [ $# -gt 0 ]; do
    case "$1" in
        --no-build) BUILD=0; shift ;;
        --install) INSTALL=${2:?--install needs a Renode folder}; shift 2 ;;
        -*) echo "error: unknown option $1" >&2; exit 1 ;;
        *) break ;;
    esac
done
REPO=$(cd "$(dirname "$0")/.." && pwd)
DEST=${1:-$(cd "$REPO/.." && pwd)/pp-renode}
INFRA_URL=${INFRA_URL:-https://github.com/renode/renode-infrastructure.git}
TLIB_URL=${TLIB_URL:-https://github.com/antmicro/tlib.git}
SOFTFLOAT_URL=${SOFTFLOAT_URL:-https://github.com/antmicro/berkeley-softfloat-3.git}
CORES=${CORES:-$ALL_CORES}
INFRA=$DEST/infrastructure
TLIB=$INFRA/src/Emulator/Cores/tlib
PATCHES=$REPO/renode/patches

identity() {
    if ! git -C "$1" config user.email >/dev/null; then
        git -C "$1" config user.name "Peripheral Pretender setup"
        git -C "$1" config user.email "pp-setup@localhost"
    fi
}

apply() {   # apply <checkout> <patch folder>
    # Byte for byte, whatever the user's git config says: keep the CRs the
    # patches carry, take whitespace as it is, do not sign
    git -C "$1" -c core.autocrlf=false -c apply.whitespace=nowarn \
        -c commit.gpgsign=false \
        am --keep-cr --whitespace=nowarn "$2"/*.patch
}

if [ ! -d "$INFRA/.git" ]; then
    # The patches must reach git am as committed (see qemu/setup.sh)
    if git -C "$REPO" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
        bad=$(git -C "$REPO" ls-files --eol -- renode/patches | awk '
            { i = substr($1, 3); w = substr($2, 3) }
            w != "" && i != w { print $NF }')
        if [ -n "$bad" ]; then
            echo "error: these patches' line endings differ from git's:" >&2
            echo "$bad" >&2
            echo "check them out again: git -C '$REPO' checkout -- renode/patches" >&2
            exit 1
        fi
    fi
    mkdir -p "$DEST"
    # renode-infrastructure is large: only the Cores project is checked out
    # (a blobless clone, sparse), which is all a tlib build reads
    git -c core.autocrlf=false clone --filter=blob:none --no-checkout \
        "$INFRA_URL" "$INFRA"
    git -C "$INFRA" config core.autocrlf false
    git -C "$INFRA" sparse-checkout set --cone src/Emulator/Cores
    git -C "$INFRA" switch -C pp/main "$INFRA_COMMIT"
    pinned=$(git -C "$INFRA" ls-tree HEAD src/Emulator/Cores/tlib | awk '{ print $3 }')
    if [ "$pinned" != "$TLIB_COMMIT" ]; then
        echo "error: Infrastructure $INFRA_COMMIT pins tlib $pinned, not $TLIB_COMMIT" >&2
        exit 1
    fi
    identity "$INFRA"
    apply "$INFRA" "$PATCHES/infrastructure"

    rm -rf "$TLIB"
    git -c core.autocrlf=false clone --no-checkout "$TLIB_URL" "$TLIB"
    git -C "$TLIB" config core.autocrlf false
    git -C "$TLIB" switch -C pp/main "$TLIB_COMMIT"
    git -C "$TLIB" -c protocol.file.allow=always \
        -c submodule.softfloat-3.url="$SOFTFLOAT_URL" \
        submodule update --init softfloat-3
    identity "$TLIB"
    apply "$TLIB" "$PATCHES/tlib"

    # Infrastructure's tlib is tlib's pp/main
    git -C "$INFRA" update-index --cacheinfo \
        "160000,$(git -C "$TLIB" rev-parse HEAD),src/Emulator/Cores/tlib"
    git -C "$INFRA" -c commit.gpgsign=false commit -q \
        -m "Cores: tlib at pp/main (Peripheral Pretender's cores)"
else
    echo "using existing checkout $INFRA ($(git -C "$INFRA" log --oneline -1))"
fi
echo "tlib $(git -C "$TLIB" log --oneline -1)"
if [ "$BUILD" = 0 ]; then
    echo "patched $INFRA and $TLIB, not built"
    exit 0
fi

if [ -n "${MSYSTEM:-}" ]; then
    generator="MinGW Makefiles"
    cores_dir=$(cygpath -m "$INFRA/src/Emulator/Cores")
else
    generator="Unix Makefiles"
    cores_dir=$INFRA/src/Emulator/Cores
fi
mkdir -p "$DEST/cores"
for core in $CORES; do
    if [ "$core" = "dspic33a" ]; then
        mkdir -p "$TLIB/arch/dspic33a" "$INFRA/src/Emulator/Cores/renode/arch/dspic33a"
        cp "$REPO/renode/dspic33a/tlib/arch/dspic33a/"*.{c,h} "$TLIB/arch/dspic33a/"
        cp "$REPO/renode/dspic33a/infrastructure/src/Emulator/Cores/renode/arch/dspic33a/renode_dspic33a_callbacks.c" \
           "$INFRA/src/Emulator/Cores/renode/arch/dspic33a/"
    fi
    out=$DEST/build/$core
    mkdir -p "$out"
    echo "building $core in $out"
    (cd "$out" &&
        cmake -G "$generator" -DTARGET_ARCH="$core" -DTARGET_WORD_SIZE=32 \
            -DCMAKE_BUILD_TYPE=Release -DHOST_ARCH=i386 "$cores_dir" \
            > cmake.log 2>&1 &&
        cmake --build . -j"${JOBS:-4}" > build.log 2>&1) || {
        echo "error: $core failed; see $out/cmake.log and $out/build.log" >&2
        exit 1
    }
    cp "$out/tlib/translate-$core-le.so" "$DEST/cores/"
    echo "built $DEST/cores/translate-$core-le.so"
done

if [ -n "$INSTALL" ]; then
    lib=$(ls -d "$INSTALL"/platform-lib/*/ 2>/dev/null | head -1)
    if [ -z "$lib" ] || ! ls "$lib"translate-*.so >/dev/null 2>&1; then
        echo "error: no platform-lib/<rid>/translate-*.so in $INSTALL" >&2
        exit 1
    fi
    for core in $CORES; do
        cp "$DEST/cores/translate-$core-le.so" "$lib"
    done
    echo "installed $CORES into $lib"
fi
