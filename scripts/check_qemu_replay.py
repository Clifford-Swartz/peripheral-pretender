# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Check that qemu/patches/ replays: run qemu/setup.sh --no-build into a
fresh folder (upstream QEMU v11.1.2 plus every patch, exactly as a new user
gets it), then compare the tree after each patch with the pp-qemu commit it
was exported from (the "From <sha>" line format-patch writes), when the
pp-qemu checkout has that commit.

    py scripts/check_qemu_replay.py [--qemu-src DIR] [--url URL] [--out DIR]
                                    [--keep] [--strict]

--qemu-src  the pp-qemu checkout the patches came from (default $PP_QEMU_SRC,
            else ../pp-qemu); without one only the replay itself is checked
--url       where setup.sh clones v11.1.2 from (default: --qemu-src, which
            has the tag and no network is needed; else upstream)
--strict    also fail when the source has none of the patches' commits

Exit status 0: every patch applied and every tree that could be compared
matched. On Windows it runs setup.sh in MSYS2 (PP_MSYS2_ROOT, default
C:/msys64), as the setup instructions do, else in Git Bash.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PATCHES = ROOT / "qemu" / "patches"
TAG = "v11.1.2"


def git(repo: Path, *args: str, check: bool = True) -> str:
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True,
                       text=True, encoding="utf-8", errors="replace")
    if check and r.returncode:
        raise RuntimeError(f"git {' '.join(args)}: {r.stderr.strip()}")
    return r.stdout


def git_bytes(repo: Path, *args: str) -> bytes:
    return subprocess.run(["git", "-C", str(repo), *args],
                          capture_output=True, check=True).stdout


def patch_shas() -> list[tuple[str, str]]:
    """(file name, commit it was exported from) for each patch, in order."""
    out = []
    for p in sorted(PATCHES.glob("[0-9][0-9][0-9][0-9]-*.patch")):
        with open(p, "rb") as f:
            first = f.readline().decode("ascii", "replace")
        m = re.match(r"From ([0-9a-f]{40}) ", first)
        out.append((p.name, m.group(1) if m else ""))
    return out


def find_bash() -> tuple[list[str], dict, bool]:
    """(bash command, environment, is MSYS2)."""
    env = dict(os.environ)
    if sys.platform != "win32":
        return ["bash"], env, False
    msys = Path(os.environ.get("PP_MSYS2_ROOT", "C:/msys64"))
    bash = msys / "usr" / "bin" / "bash.exe"
    if bash.is_file():
        env.update(MSYSTEM="UCRT64", CHERE_INVOKING="1")
        return [str(bash), "-l"], env, True
    gitbash = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / \
        "Git" / "bin" / "bash.exe"
    if gitbash.is_file():
        return [str(gitbash)], env, False
    raise SystemExit("no bash: install MSYS2 (see SETUP.md) or Git for "
                     "Windows")


def sh_quote(s: str) -> str:
    return "'" + s.replace("'", "'\\''") + "'"


def replay(dest: Path, url: str | None) -> int:
    """Run setup.sh --no-build into @dest; returns its exit status."""
    bash, env, msys = find_bash()
    script = (ROOT / "qemu" / "setup.sh").as_posix()
    target = dest.as_posix()
    if url is None:
        url_expr = ""
    elif Path(url).is_dir() and msys:
        # MSYS2's git takes a local repository as a file:// URL of its
        # POSIX path (a "C:" would read as an ssh host)
        url_expr = f'QEMU_URL="file://$(cygpath -u {sh_quote(url)})" '
    elif Path(url).is_dir():
        url_expr = f"QEMU_URL={sh_quote(Path(url).resolve().as_posix())} "
    else:
        url_expr = f"QEMU_URL={sh_quote(url)} "
    cmd = f"{url_expr}bash {sh_quote(script)} --no-build {sh_quote(target)}"
    print(f"[replay] {cmd}", flush=True)
    # No background 'git gc --auto' after git am: it would still be
    # writing into .git while the checkout is removed
    env.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="gc.auto",
               GIT_CONFIG_VALUE_0="0")
    return subprocess.run([*bash, "-c", cmd], env=env).returncode


def has_commit(repo: Path, sha: str) -> bool:
    return subprocess.run(["git", "-C", str(repo), "cat-file", "-e",
                           f"{sha}^{{commit}}"],
                          capture_output=True).returncode == 0


def rmtree(path: Path) -> None:
    """Remove a checkout; git makes its object files read-only."""
    def writable(func, p, _exc):
        os.chmod(p, 0o700)
        func(p)
    if path.exists():
        shutil.rmtree(path, onexc=writable)


def tree_files(repo: Path, tree: str) -> dict[str, str]:
    out = {}
    for line in git(repo, "ls-tree", "-r", "-z", tree).split("\0"):
        if line:
            meta, path = line.split("\t", 1)
            out[path] = meta.split()[2]
    return out


def explain(src: Path, src_tree: str, dest: Path, tree: str) -> None:
    """Print the files that differ, and whether only line endings do."""
    a, b = tree_files(src, src_tree), tree_files(dest, tree)
    paths = sorted(p for p in set(a) | set(b) if a.get(p) != b.get(p))
    for p in paths[:40]:
        if p not in a or p not in b:
            print(f"    {p}: only in {'the source' if p in a else 'the replay'}")
            continue
        x = git_bytes(src, "cat-file", "blob", a[p])
        y = git_bytes(dest, "cat-file", "blob", b[p])
        why = "line endings only" if x.replace(b"\r\n", b"\n") == \
            y.replace(b"\r\n", b"\n") else "content"
        cr_x, cr_y = x.count(b"\r"), y.count(b"\r")
        print(f"    {p}: {why} (source {cr_x} CRs, replay {cr_y})")
    if len(paths) > 40:
        print(f"    ... {len(paths) - 40} more")


def compare(src: Path, dest: Path, strict: bool) -> bool:
    patches = patch_shas()
    replayed = git(dest, "rev-list", "--reverse", f"{TAG}..HEAD").split()
    if len(replayed) != len(patches):
        print(f"[replay] {len(replayed)} commits for {len(patches)} patches")
        return False
    checked, missing, ok = 0, [], True
    for (name, sha), commit in zip(patches, replayed):
        if not sha or not has_commit(src, sha):
            missing.append(name)
            continue
        want = git(src, "rev-parse", f"{sha}^{{tree}}").strip()
        got = git(dest, "rev-parse", f"{commit}^{{tree}}").strip()
        checked += 1
        if want != got:
            print(f"[replay] {name}: the tree differs from {sha[:12]}'s")
            explain(src, want, dest, got)
            ok = False
            break
    print(f"[replay] {checked} of {len(patches)} trees compared with "
          f"{src}" + (f"; not in it: {len(missing)} ({missing[0]} ...)"
                      if missing else ""))
    last = patches[-1][1]
    if ok and last and patches[-1][0] not in missing:
        ahead = git(src, "rev-list", "--count", f"{last}..HEAD",
                    check=False).strip()
        print(f"[replay] the tree after {patches[-1][0][:4]} equals "
              f"{last[:12]}'s ({git(src, 'rev-parse', last + '^{tree}').strip()})"
              + (f"; the source's HEAD is {ahead} commits further on (not "
                 "exported yet)" if ahead not in ("", "0") else ""))
    if strict and checked == 0:
        print("[replay] --strict: no tree could be compared")
        return False
    return ok


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    default_src = os.environ.get("PP_QEMU_SRC") or str(ROOT.parent / "pp-qemu")
    ap.add_argument("--qemu-src", type=Path, default=Path(default_src))
    ap.add_argument("--url")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--keep", action="store_true",
                    help="keep the replayed checkout")
    ap.add_argument("--strict", action="store_true")
    args = ap.parse_args(argv)
    src = args.qemu_src if (args.qemu_src / ".git").exists() else None
    url = args.url
    if url is None and src is not None and \
            git(src, "rev-parse", "-q", "--verify", f"refs/tags/{TAG}",
                check=False).strip():
        url = str(src)
    base = args.out or Path(tempfile.mkdtemp(prefix="pp-replay-"))
    base.mkdir(parents=True, exist_ok=True)
    dest = base / "pp-qemu"
    if dest.exists():
        raise SystemExit(f"{dest} exists: setup.sh would reuse it")
    try:
        status = replay(dest, url)
        if status:
            print(f"[replay] setup.sh failed ({status}): its message, or "
                  "git am's, is above")
            return 1
        if src is None:
            print("[replay] every patch applied; no pp-qemu checkout to "
                  "compare trees with" + (" (--strict)" if args.strict else ""))
            return 1 if args.strict else 0
        return 0 if compare(src, dest, args.strict) else 1
    finally:
        if not args.keep:
            rmtree(base if args.out is None else dest)


if __name__ == "__main__":
    sys.exit(main())
