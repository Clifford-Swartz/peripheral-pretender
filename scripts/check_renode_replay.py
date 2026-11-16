# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Check that renode/patches/ replays: run renode/setup.sh --no-build into a
fresh folder (tlib and renode-infrastructure at their pins plus every
patch, exactly as a new user gets them), then compare the trees with the
branches the series came from:

- each patch's tree with the commit it was exported from (the "From <sha>"
  line format-patch writes), when the source has that commit;
- tlib after the last patch with the source tlib's pp/main (the branch that
  merges the cores' pp/<core> branches), tree for tree;
- Infrastructure with the source Infrastructure's pp/main, every path but
  the tlib pointer, and the replay's tlib pointer with the replayed tlib.

    py scripts/check_renode_replay.py [--src DIR] [--out DIR] [--keep]
                                      [--strict] [--network]

--src      the folder with the source checkouts: tlib/ (pp/main and the
           linear pp/series the tlib patches came from), infra/ (the same
           for renode-infrastructure) and softfloat-3.git (default
           $PP_RENODE_SRC); setup.sh clones from them, so no network is
           needed. Without one, or with --network, it clones from GitHub
           and checks only that every patch applies.
--strict   also fail when the source has none of the patches' commits

Exit status 0: every patch applied and every tree that could be compared
matched. On Windows it runs setup.sh in MSYS2 (PP_MSYS2_ROOT, default
C:/msys64), else in Git Bash.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_qemu_replay import (explain, find_bash, git, has_commit,  # noqa: E402
                               rmtree, sh_quote)

ROOT = Path(__file__).resolve().parents[1]
PATCHES = ROOT / "renode" / "patches"
INFRA_PIN = "066a7f13c052215632d469c995c89aea37c573b1"
TLIB_PIN = "167decf9129758829762e582939128c0694e90d6"
TLIB_PATH = "src/Emulator/Cores/tlib"


def patch_shas(series: str) -> list[tuple[str, str]]:
    """(file name, commit it was exported from) for each patch, in order."""
    out = []
    for p in sorted((PATCHES / series).glob("[0-9][0-9][0-9][0-9]-*.patch")):
        with open(p, "rb") as f:
            first = f.readline().decode("ascii", "replace")
        m = re.match(r"From ([0-9a-f]{40}) ", first)
        out.append((p.name, m.group(1) if m else ""))
    return out


def url_expr(name: str, path: Path, msys: bool, transport: bool = False) -> str:
    """NAME=<url> for setup.sh: a local repository (MSYS2's git takes a
    POSIX path; file:// when @transport, so a --filter clone goes through
    upload-pack)."""
    if msys:
        posix = f"$(cygpath -u {sh_quote(str(path))})"
        return f'{name}="{"file://" if transport else ""}{posix}" '
    url = path.resolve().as_posix()
    return f"{name}={sh_quote(('file://' if transport else '') + url)} "


def replay(dest: Path, src: Path | None) -> int:
    """Run setup.sh --no-build into @dest; returns its exit status."""
    bash, env, msys = find_bash()
    script = (ROOT / "renode" / "setup.sh").as_posix()
    urls = ""
    if src is not None:
        urls = (url_expr("INFRA_URL", src / "infra", msys, transport=True)
                + url_expr("TLIB_URL", src / "tlib", msys)
                + url_expr("SOFTFLOAT_URL", src / "softfloat-3.git", msys))
    cmd = f"{urls}bash {sh_quote(script)} --no-build {sh_quote(dest.as_posix())}"
    print(f"[replay] {cmd}", flush=True)
    env.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="gc.auto",
               GIT_CONFIG_VALUE_0="0")
    return subprocess.run([*bash, "-c", cmd], env=env).returncode


def compare_series(series: str, src: Path, dest: Path, base: str,
                   skip_last: int = 0) -> tuple[bool, int, list[str]]:
    """Each patch's tree against its source commit: (ok, compared, the
    patches whose commit the source lacks)."""
    patches = patch_shas(series)
    replayed = git(dest, "rev-list", "--reverse", f"{base}..HEAD").split()
    if skip_last:
        replayed = replayed[:-skip_last]
    if len(replayed) != len(patches):
        print(f"[{series}] {len(replayed)} commits for {len(patches)} patches")
        return False, 0, []
    checked, missing = 0, []
    for (name, sha), commit in zip(patches, replayed):
        if not sha or not has_commit(src, sha):
            missing.append(name)
            continue
        want = git(src, "rev-parse", f"{sha}^{{tree}}").strip()
        got = git(dest, "rev-parse", f"{commit}^{{tree}}").strip()
        checked += 1
        if want != got:
            print(f"[{series}] {name}: the tree differs from {sha[:12]}'s")
            explain(src, want, dest, got)
            return False, checked, missing
    print(f"[{series}] {checked} of {len(patches)} patch trees equal their "
          f"source commits" + (f"; not in the source: {len(missing)}"
                               if missing else ""))
    return True, checked, missing


def entries(repo: Path, tree: str) -> dict[str, str]:
    """path -> 'mode sha' for every entry of @tree, gitlinks included,
    read without the blobs (the replay's Infrastructure is blobless)."""
    out = {}
    for line in git(repo, "ls-tree", "-r", "-z", tree).split("\0"):
        if line:
            meta, path = line.split("\t", 1)
            mode, _, sha = meta.split()
            out[path] = f"{mode} {sha}"
    return out


def compare(src: Path, dest: Path, strict: bool) -> bool:
    tsrc, isrc = src / "tlib", src / "infra"
    tdst = dest / "infrastructure" / TLIB_PATH
    idst = dest / "infrastructure"
    ok, n1, _ = compare_series("tlib", tsrc, tdst, TLIB_PIN)
    if not ok:
        return False
    # Infrastructure: the series, then setup.sh's commit of the tlib pointer
    ok, n2, _ = compare_series("infrastructure", isrc, idst, INFRA_PIN, 1)
    if not ok:
        return False

    main = git(tsrc, "rev-parse", "pp/main^{tree}").strip()
    got = git(tdst, "rev-parse", "HEAD^{tree}").strip()
    if main != got:
        print(f"[tlib] the replayed tree differs from pp/main's ({main[:12]})")
        explain(tsrc, main, tdst, got)
        return False
    print(f"[tlib] the replayed tree equals pp/main's "
          f"({git(tsrc, 'rev-parse', '--short', 'pp/main').strip()}, tree {main[:12]})")

    want, have = entries(isrc, "pp/main"), entries(idst, "HEAD")
    pointer = have.pop(TLIB_PATH, "")
    want.pop(TLIB_PATH, None)
    diff = sorted(p for p in set(want) | set(have) if want.get(p) != have.get(p))
    if diff:
        print(f"[infrastructure] {len(diff)} paths differ from pp/main's: "
              + ", ".join(diff[:10]))
        return False
    tlib_head = git(tdst, "rev-parse", "HEAD").strip()
    if pointer != f"160000 {tlib_head}":
        print(f"[infrastructure] tlib pointer {pointer!r}, the replayed tlib "
              f"is {tlib_head}")
        return False
    print(f"[infrastructure] the replayed tree equals pp/main's "
          f"({git(isrc, 'rev-parse', '--short', 'pp/main').strip()}) but the "
          f"tlib pointer, which is the replayed tlib ({tlib_head[:12]})")
    if strict and n1 + n2 == 0:
        print("[replay] --strict: no patch tree could be compared")
        return False
    return True


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--src", type=Path,
                    default=Path(os.environ["PP_RENODE_SRC"])
                    if os.environ.get("PP_RENODE_SRC") else None)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--keep", action="store_true",
                    help="keep the replayed checkouts")
    ap.add_argument("--strict", action="store_true")
    ap.add_argument("--network", action="store_true",
                    help="clone from GitHub even with --src")
    args = ap.parse_args(argv)
    src = args.src if args.src and (args.src / "tlib" / ".git").exists() \
        and (args.src / "infra" / ".git").exists() else None
    base = args.out or Path(tempfile.mkdtemp(prefix="pp-renode-replay-"))
    base.mkdir(parents=True, exist_ok=True)
    dest = base / "pp-renode"
    if dest.exists():
        raise SystemExit(f"{dest} exists: setup.sh would reuse it")
    try:
        status = replay(dest, None if args.network else src)
        if status:
            print(f"[replay] setup.sh failed ({status}): its message, or "
                  "git am's, is above")
            return 1
        if src is None:
            print("[replay] every patch applied; no source checkouts to "
                  "compare trees with" + (" (--strict)" if args.strict else ""))
            return 1 if args.strict else 0
        return 0 if compare(src, dest, args.strict) else 1
    finally:
        if not args.keep:
            rmtree(base if args.out is None else dest)


if __name__ == "__main__":
    sys.exit(main())
