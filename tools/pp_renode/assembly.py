# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Our C# models as one assembly, compiled once (docs/design/packs.md, R5).

Renode compiles a model at each "include @PP_x.cs": every session spent
12-25 s in Roslyn before the CPU ran. Here every file in models/ is
compiled together into one DLL, by Renode's own compiler (AdHocCompiler,
the one "include" uses, driven from Renode's Python), against the Renode
that will load it; a session loads it in well under a second through
Renode's TypeManager, as "include" does with the DLL it compiles.

The DLL is cached as <key>.dll, the key a hash of the model sources and of
the Renode that compiled it (its Infrastructure.dll and Renode.dll), so a
change to either builds a new one:

- ~/.pp/renode-models/ ($PP_RENODE_MODELS_CACHE moves it): built on first
  use, by whichever process needs it first (the others wait for it);
- the renode pack's renode-models/: built when the pack is staged
  (scripts/build_vsix.py), so an install never compiles.

PP_RENODE_MODELS=source includes the sources as before (working on a
model: Renode's own compile errors, nothing cached); a DLL that cannot be
built falls back to the sources too.

    py -m tools.pp_renode.assembly [--out DIR]   # build it now, say where
"""

from __future__ import annotations

import argparse
import functools
import hashlib
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from tools import store

from .platform import MODELS
from .run import _monitor_path, find_renode, own_config

FORMAT = 1                  # bump when how the DLL is built changes
PACKED = "renode-models"    # the renode pack's folder of prebuilt DLLs
BUILD_S = 600               # one compile of every model, on a busy host
LOCK_STALE_S = 900


class BuildError(RuntimeError):
    """Renode could not compile the models: its words."""


def sources() -> list[Path]:
    """Every C# model, in a fixed order."""
    return sorted(MODELS.glob("*.cs"), key=lambda p: p.name)


@functools.lru_cache(maxsize=None)
def _renode_id(renode: str, stamp: tuple) -> str:
    h = hashlib.sha256()
    folder = Path(renode).parent
    for name in ("Infrastructure.dll", "Renode.dll"):
        f = folder / name
        h.update(name.encode())
        if f.is_file():
            h.update(f.read_bytes())
    return h.hexdigest()


def renode_id(renode: Path) -> str:
    """What identifies @renode's build: a hash of the assemblies the models
    compile against."""
    folder = Path(renode).parent
    stamp = tuple((f.stat().st_size, f.stat().st_mtime_ns)
                  if f.is_file() else None
                  for f in (folder / "Infrastructure.dll",
                            folder / "Renode.dll"))
    return _renode_id(str(Path(renode).resolve()), stamp)


def key(renode: Path, files: list[Path] | None = None) -> str:
    """The cache key: the model sources, @renode's build and FORMAT."""
    h = hashlib.sha256(f"pp-renode-models {FORMAT}\n".encode())
    h.update(renode_id(renode).encode())
    for f in files if files is not None else sources():
        data = f.read_bytes()
        h.update(f"\n{f.name} {len(data)}\n".encode())
        h.update(data)
    return h.hexdigest()[:24]


def cache_dir() -> Path:
    env = os.environ.get("PP_RENODE_MODELS_CACHE")
    return Path(env) if env else Path.home() / ".pp" / "renode-models"


def find(renode: Path) -> Path | None:
    """The DLL for these sources and @renode, if one is built."""
    name = f"{key(renode)}.dll"
    for p in (cache_dir() / name, store.find(f"{PACKED}/{name}")):
        if p and p.is_file() and p.stat().st_size:
            return p
    return None


_BUILD_PY = """\
# Peripheral Pretender: our models, compiled by Renode's own compiler
from System import Array, String
from System.IO import File
from Antmicro.Renode.Utilities import AdHocCompiler
try:
    _pp_out = AdHocCompiler().Compile(Array[String]({sources!r}))
    File.Copy(_pp_out, {target!r}, True)
except Exception as _pp_e:
    _pp_f = open({errors!r}, 'w')
    _pp_f.write(str(_pp_e))
    _pp_f.close()
"""


def build(renode: Path | None = None, out: Path | None = None) -> Path:
    """Compile every model into @out/<key>.dll with @renode (default: the
    one find_renode() gives, into cache_dir()); its path. Raises
    BuildError with Renode's words if it does not compile."""
    renode = Path(renode or find_renode())
    files = sources()
    out = Path(out or cache_dir())
    out.mkdir(parents=True, exist_ok=True)
    target = out / f"{key(renode, files)}.dll"
    with tempfile.TemporaryDirectory(prefix="pp-renode-build-") as tmp:
        home = Path(tmp)
        part = home / "models.dll"
        errors = home / "errors.txt"
        script = home / "build.py"
        script.write_text(_BUILD_PY.format(
            sources=[str(f) for f in files], target=str(part),
            errors=str(errors)), encoding="utf-8")
        resc = home / "build.resc"
        resc.write_text(f"include @{_monitor_path(script)}\nquit\n",
                        encoding="utf-8")
        try:
            proc = subprocess.run(
                [str(renode), "--disable-gui", "--plain", "--port", "-1",
                 *own_config(home), _monitor_path(resc)],
                capture_output=True, text=True, errors="replace",
                timeout=BUILD_S, stdin=subprocess.DEVNULL)
            said = proc.stdout + proc.stderr
        except subprocess.TimeoutExpired:
            raise BuildError(f"Renode did not compile the models in "
                             f"{BUILD_S} s") from None
        if errors.is_file():
            raise BuildError(errors.read_text(encoding="utf-8",
                                              errors="replace")[-4000:])
        if not part.is_file() or not part.stat().st_size:
            raise BuildError("Renode wrote no assembly: "
                             + " ".join(said.split())[-1000:])
        # Into place in one step: a Renode may have the old one open
        tmp_target = target.with_suffix(f".{os.getpid()}.part")
        tmp_target.write_bytes(part.read_bytes())
        try:
            os.replace(tmp_target, target)
        except OSError:
            # Another process put the same one there and has it open
            tmp_target.unlink(missing_ok=True)
            if not target.is_file():
                raise
    _prune(out, keep=target)
    return target


def _prune(folder: Path, keep: Path, age_s: float = 7 * 86400) -> None:
    """Old builds no one has used for @age_s; one open stays."""
    now = time.time()
    for p in folder.glob("*.dll"):
        try:
            if p != keep and now - p.stat().st_mtime > age_s:
                p.unlink()
        except OSError:
            pass


def ensure(renode: Path | None = None) -> Path:
    """The DLL, built now if there is none: one process builds, the others
    wait for it."""
    renode = Path(renode or find_renode())
    found = find(renode)
    if found:
        return found
    folder = cache_dir()
    folder.mkdir(parents=True, exist_ok=True)
    lock = folder / f"{key(renode)}.lock"
    deadline = time.monotonic() + BUILD_S + 60
    while True:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                stale = time.time() - lock.stat().st_mtime > LOCK_STALE_S
            except OSError:
                continue                # gone between the two: try again
            if stale:
                lock.unlink(missing_ok=True)
                continue
            found = find(renode)
            if found:
                return found
            if time.monotonic() > deadline:
                raise BuildError("another process is building the models "
                                 f"and has not finished ({lock})")
            time.sleep(0.5)
            continue
        os.close(fd)
        try:
            return find(renode) or build(renode, folder)
        finally:
            lock.unlink(missing_ok=True)


_LOAD_PY = """\
# Peripheral Pretender: our models, precompiled (tools/pp_renode/assembly.py)
from System.Reflection import Assembly
from Antmicro.Renode.Utilities import TypeManager
Assembly.LoadFrom({dll!r})
if not TypeManager.Instance.ScanFile({dll!r}):
    raise Exception('Renode did not take ' + {dll!r})
"""


def use_source() -> bool:
    return os.environ.get("PP_RENODE_MODELS", "").lower() == "source"


_SOURCE_PY = """\
# Compile a source set together: alphabetic per-file includes lose base classes
# and cross-file dependencies in a fresh shared host.
from System import Array, String
from System.Reflection import Assembly
from Antmicro.Renode.Utilities import AdHocCompiler, TypeManager
_pp_source_dll = AdHocCompiler().Compile(Array[String]({sources!r}))
Assembly.LoadFrom(_pp_source_dll)
if not TypeManager.Instance.ScanFile(_pp_source_dll):
    raise Exception('Renode did not take source models')
"""


def prelude(models: list[Path], folder: Path,
            renode: Path | None = None) -> tuple[list[str], Path | None]:
    """The monitor lines that bring @models into a Renode before its
    platform loads, and the DLL they load (None: the sources, compiled by
    Renode as it starts). A loader script is written into @folder."""
    files = {m.resolve() for m in models}
    if not use_source() and files <= {s.resolve() for s in sources()}:
        try:
            dll = ensure(renode)
        except (BuildError, OSError) as exc:
            print(f"pp_renode: models from source ({exc})"[:2000],
                  file=sys.stderr)
        else:
            loader = Path(folder) / "pp_models.py"
            loader.write_text(_LOAD_PY.format(dll=dll.resolve().as_posix()),
                              encoding="utf-8")
            return [f"include @{_monitor_path(loader)}"], dll
    loader = Path(folder) / "pp_models_source.py"
    loader.write_text(_SOURCE_PY.format(sources=[m.resolve().as_posix() for m in models]), encoding="utf8")
    return [f"include @{_monitor_path(loader)}"], None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="py -m tools.pp_renode.assembly",
                                 description=__doc__.split("\n")[0])
    ap.add_argument("--out", type=Path, default=None,
                    help="where to write <key>.dll (default: the cache, "
                         + str(cache_dir()) + ")")
    ap.add_argument("--renode", type=Path, default=None,
                    help="renode.exe to compile with (default: find_renode)")
    a = ap.parse_args(argv)
    t0 = time.monotonic()
    path = build(a.renode, a.out) if a.out else ensure(a.renode)
    print(f"{path} ({time.monotonic() - t0:.1f} s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
