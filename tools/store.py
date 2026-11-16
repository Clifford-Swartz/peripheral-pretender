# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Where the engine's content comes from, and how packs get here
(docs/design/packs.md).

A pack keeps its files at their paths in the repository, so reading from
packs is an overlay: ``find("devices/atsamd21j18a.json")`` looks in this
checkout, then in each installed pack. A checkout's own files always win, so
a stale pack never hides the code being worked on, and a slim install, whose
root holds only the core, reads everything else from packs.

Packs live in ``~/.pp/packs/<id>/<version>/`` ($PP_PACKS moves it). An install
can also carry read-only ones in ``<root>/packs/<id>/<version>/`` (the VSIX's).
The newest version of each id is the one read.

Nothing here imports the rest of the project: tools/__init__.py uses it.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform as _platform
import re
import shutil
import site
import sys
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath
from typing import Callable, Iterable

ROOT = Path(__file__).resolve().parents[1]
BOARDS = "tools/pp_web/boards"
INDEX_FORMAT = 1
# Where published packs are listed (a release of the public repository);
# $PP_PACK_INDEX or --index names another index, a URL or a file
DEFAULT_INDEX = ("https://github.com/Clifford-Swartz/peripheral-pretender/"
                 "releases/download/packs/packs.json")
TIMEOUT_S = 20
CHUNK = 1 << 16


class PackError(RuntimeError):
    """What went wrong with a pack, in words for the person installing it."""


# -- what is installed ---------------------------------------------------------

_lock = threading.Lock()
_generation = 0
_cache: dict[tuple, list[dict]] = {}


def home() -> Path:
    """Where packs are installed."""
    return Path(os.environ.get("PP_PACKS") or Path.home() / ".pp" / "packs")


def bundled() -> Path:
    """The packs an install carries with it; never removed."""
    return ROOT / "packs"


def generation() -> int:
    """Changes whenever the installed packs do, for anything that caches
    what it read from them."""
    return _generation


def changed() -> None:
    """The installed packs changed: read them again."""
    global _generation
    with _lock:
        _generation += 1
        _cache.clear()


def version_key(version: str) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", version)[:3])


def satisfies(version: str, spec: str) -> bool:
    """Whether @version meets @spec (">=1.2"; nothing else is used)."""
    if not spec.startswith(">="):
        raise PackError(f"cannot read the version requirement {spec!r}")
    have, need = version_key(version), version_key(spec[2:])
    width = max(len(have), len(need))
    return have + (0,) * (width - len(have)) >= need + (0,) * (width - len(need))


def _scan() -> list[dict]:
    newest: dict[str, dict] = {}
    for base in (home(), bundled()):
        if not base.is_dir():
            continue
        for path in sorted(base.glob("*/*/pack.json")):
            if path.parent.name.startswith("."):
                continue                        # an install on its way
            try:
                m = json.loads(path.read_text(encoding="utf-8"))
                key = version_key(m["version"])
            except (OSError, ValueError, KeyError, TypeError):
                continue                        # half a pack is no pack
            m["root"] = str(path.parent)
            m["removable"] = base == home()
            have = newest.get(m["id"])
            if have is None or key > version_key(have["version"]):
                newest[m["id"]] = m
    return [newest[k] for k in sorted(newest)]


def installed() -> list[dict]:
    """The manifest of each installed pack, its newest version, with
    "root" (where it is) and "removable"."""
    key = (os.environ.get("PP_PACKS"), _generation)
    with _lock:
        found = _cache.get(key)
    if found is None:
        found = _scan()
        with _lock:
            _cache[key] = found
    return found


def manifest(pack_id: str) -> dict | None:
    return next((m for m in installed() if m["id"] == pack_id), None)


def roots() -> list[Path]:
    """Where a file may be, in order: this checkout, then each pack."""
    return [ROOT, *(Path(m["root"]) for m in installed())]


def find(rel: str | os.PathLike[str]) -> Path | None:
    """The file or folder at @rel (a path from the project root), or None."""
    for root in roots():
        path = root / rel
        if path.exists():
            return path
    return None


def path(rel: str | os.PathLike[str]) -> Path:
    """As find(), but where it would be in this checkout when it is nowhere,
    for callers that test it or report it."""
    return find(rel) or ROOT / rel


def board_folders() -> list[Path]:
    """Folders of boards, the first that has a board wins: each of
    $PP_BOARDS, this checkout, the packs."""
    extra = [Path(d) for d in os.environ.get("PP_BOARDS", "").split(os.pathsep)
             if d]
    return extra + [root / BOARDS for root in roots()]


def boards() -> dict[str, Path]:
    """Board id -> its folder, for every board here."""
    found: dict[str, Path] = {}
    for folder in board_folders():
        for board in sorted(folder.glob("*/board.json")):
            found.setdefault(board.parent.name, board.parent)
    return dict(sorted(found.items()))


def board(board_id: object) -> Path | None:
    """The folder of board @board_id; a name is only ever looked up, so it
    cannot walk out of the boards."""
    return boards().get(str(board_id))


def _catalog(name: str) -> list | dict | None:
    path_ = ROOT / "tools" / "pp_web" / f"{name}.json"
    if path_.is_file():
        return json.loads(path_.read_text(encoding="utf-8"))
    return None


def templates() -> list[dict]:
    """The templates here: the checkout's, and each board pack's."""
    found = list(_catalog("templates") or [])
    seen = {t["id"] for t in found}
    for m in installed():
        found += [t for t in m.get("templates", []) if t["id"] not in seen]
        seen |= {t["id"] for t in m.get("templates", [])}
    return found


def parts() -> dict[str, dict]:
    """The packaged parts the bench can hold (tools/pp_web/parts.json):
    {type: {"name", "class", "pins", "footprint", ...}}."""
    return {k: v for k, v in (_catalog("parts") or {}).items()
            if isinstance(v, dict)}


def clicks() -> dict[str, dict]:
    """The Click catalog here: the checkout's, and each Click pack's."""
    found = dict(_catalog("clicks") or {})
    for m in installed():
        for cid, entry in m.get("clicks", {}).items():
            found.setdefault(cid, entry)
    return found


def activate() -> list[str]:
    """Make the Python that packs carry importable: their tools/ joins this
    package's, and their site-packages (a pack's wheels) join the path after
    what is already there. Returns the extra tools/ folders."""
    extra = []
    for m in installed():
        root = Path(m["root"])
        if (root / "tools").is_dir():
            extra.append(str(root / "tools"))
        if (root / "site-packages").is_dir():
            site.addsitedir(str(root / "site-packages"))
    return extra


# -- what can be installed -----------------------------------------------------

def platform_tag() -> str:
    machine = _platform.machine().lower()
    arch = {"amd64": "x64", "x86_64": "x64", "aarch64": "arm64"}.get(machine,
                                                                     machine)
    return f"{sys.platform}-{arch}"


def core_version() -> str:
    """The version of this engine: the core's manifest in an install, the
    extension's version in a checkout."""
    for rel, key in (("pack.json", "version"),
                     ("vscode/package.json", "version")):
        try:
            return json.loads((ROOT / rel).read_text(encoding="utf-8"))[key]
        except (OSError, ValueError, KeyError):
            continue
    return "0.0.0"


def index_source(source: str | None = None) -> str:
    return source or os.environ.get("PP_PACK_INDEX") or DEFAULT_INDEX


def _is_url(source: str) -> bool:
    return re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]+://", source) is not None


def _check_url(url: str) -> None:
    """Packs come over HTTPS; plain HTTP only from this machine."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme == "https":
        return
    if parts.scheme == "http" and parts.hostname in ("127.0.0.1", "localhost"):
        return
    raise PackError(f"will not fetch packs from {url}: use https")


def _open(url: str):
    _check_url(url)
    try:
        return urllib.request.urlopen(url, timeout=TIMEOUT_S)
    except urllib.error.HTTPError as e:
        raise PackError(f"{url}: {e.code} {e.reason}") from None
    except (urllib.error.URLError, OSError) as e:
        raise PackError(f"cannot reach {url}: "
                        f"{getattr(e, 'reason', e)}") from None


def read_index(source: str | None = None) -> dict:
    """The index at @source. A good one is kept, so that what is on offer can
    still be shown offline (cached_index)."""
    source = index_source(source)
    try:
        if _is_url(source):
            with _open(source) as r:
                data = r.read()
        else:
            data = Path(source).read_bytes()
        index = json.loads(data.decode("utf-8"))
    except OSError as e:
        raise PackError(f"cannot read {source}: {e}") from None
    except ValueError:
        raise PackError(f"{source} is not a pack index") from None
    if not isinstance(index, dict) or not isinstance(index.get("packs"), list):
        raise PackError(f"{source} is not a pack index")
    if index.get("format") != INDEX_FORMAT:
        raise PackError(f"{source}: index format {index.get('format')}; this "
                        f"version reads {INDEX_FORMAT}, update Peripheral "
                        "Pretender")
    index["source"] = source
    home().mkdir(parents=True, exist_ok=True)
    (home() / "index.json").write_text(json.dumps(index), encoding="utf-8")
    return index


def cached_index() -> dict | None:
    """The last index read, if any."""
    try:
        return json.loads((home() / "index.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _candidates(index: dict, pack_id: str) -> list[dict]:
    tag = platform_tag()
    entries = [e for e in index["packs"] if e.get("id") == pack_id and
               e.get("platform", "any") in ("any", tag)]
    return sorted(entries, key=lambda e: version_key(e["version"]),
                  reverse=True)


def _has(pack_id: str, spec: str, chosen: dict[str, dict]) -> bool:
    if pack_id == "core":
        return satisfies(core_version(), spec)
    have = chosen.get(pack_id) or manifest(pack_id)
    return have is not None and satisfies(have["version"], spec)


def plan(ids: Iterable[str], index: dict, force: bool = False) -> list[dict]:
    """Index entries to install so that @ids work, what each needs first.
    Packs already here at a good version are left alone, unless asked for
    by name with @force."""
    order: list[dict] = []
    chosen: dict[str, dict] = {}

    def need(pack_id: str, spec: str, wanted_by: str) -> None:
        if pack_id == "core":
            if not satisfies(core_version(), spec):
                raise PackError(
                    f"{wanted_by} needs Peripheral Pretender {spec[2:]} or "
                    f"newer; this is {core_version()}")
            return
        if _has(pack_id, spec, chosen):
            return
        add(pack_id, spec, wanted_by)

    def add(pack_id: str, spec: str | None, wanted_by: str | None) -> None:
        entries = [e for e in _candidates(index, pack_id)
                   if spec is None or satisfies(e["version"], spec)]
        if not entries:
            names = f" ({wanted_by} needs it)" if wanted_by else ""
            raise PackError(f"no pack {pack_id} for {platform_tag()}{names}")
        entry = entries[0]
        chosen[pack_id] = entry
        for dep, dep_spec in sorted(entry.get("requires", {}).items()):
            need(dep, dep_spec, pack_id)
        order.append(entry)

    for pack_id in ids:
        if pack_id in chosen:
            continue
        here = manifest(pack_id)
        if force or here is None:
            add(pack_id, None, None)
        else:
            for dep, dep_spec in sorted(here.get("requires", {}).items()):
                need(dep, dep_spec, pack_id)
    _check_chips(order, chosen)
    return order


def _check_chips(order: list[dict], chosen: dict[str, dict]) -> None:
    """A kit runs on any engine that has its chip: refuse, with the reason,
    one that does not, rather than a board that stops at start."""
    for entry in order:
        chips = entry.get("provides", {}).get("chips")
        if entry.get("kind") != "board" or not chips:
            continue
        for dep in entry.get("requires", {}):
            engine = chosen.get(dep) or manifest(dep)
            if not dep.startswith("qemu-") or engine is None:
                continue
            has = engine.get("provides", {}).get("chips")
            lacking = sorted(set(chips) - set(has)) if has else []
            if lacking:
                raise PackError(
                    f"{entry['id']} needs a newer {dep}: version "
                    f"{engine['version']} has no {', '.join(lacking)}")


def _pack_url(entry: dict, index: dict) -> str:
    return urllib.parse.urljoin(index.get("source", ""), entry["url"]) \
        if _is_url(index.get("source", "")) else entry["url"]


def _safe_members(z: zipfile.ZipFile, entry: dict | None) -> list[zipfile.ZipInfo]:
    """The members of pack @z, refusing anything that would land outside it
    or is not what the index says."""
    members = []
    total = 0
    for info in z.infolist():
        name = info.filename
        posix = PurePosixPath(name)
        mode = info.external_attr >> 16
        if name.startswith(("/", "\\")) or "\\" in name or ":" in name or \
                ".." in posix.parts or (mode & 0o170000) == 0o120000:
            raise PackError(f"refusing a pack with the path {name!r}")
        total += info.file_size
        members.append(info)
    if entry and "size" in entry and total != entry["size"]:
        raise PackError(f"{entry['id']}: unpacks to {total} bytes, the index "
                        f"says {entry['size']}")
    return members


def unpack(archive: Path, entry: dict | None = None,
           base: Path | None = None) -> dict:
    """Install the pack in @archive into @base (default: home()), whole or
    not at all: its pack.json is written last, and a folder without one is
    no pack (_scan). Returns its manifest.

    The files land in place, not in a folder renamed at the end: on Windows
    an open handle on any file under a folder stops the folder's rename
    (WinError 5), and a virus scanner or an editor's indexer opens new files
    as they land; the Renode pack's 2000 files met one in build_vsix.py."""
    base = base or home()
    try:
        z = zipfile.ZipFile(archive)
    except zipfile.BadZipFile:
        raise PackError(f"{archive.name} is not a pack") from None
    with z:
        members = _safe_members(z, entry)
        try:
            m = json.loads(z.read("pack.json").decode("utf-8"))
            pack_id, version = m["id"], m["version"]
        except (KeyError, ValueError):
            raise PackError(f"{archive.name} has no pack.json") from None
        if entry and (pack_id, version) != (entry["id"], entry["version"]):
            raise PackError(f"expected {entry['id']} {entry['version']}, the "
                            f"file holds {pack_id} {version}")
        if not re.fullmatch(r"[a-z0-9][a-z0-9._-]*", pack_id) or \
                not re.fullmatch(r"\d+(\.\d+){0,2}", version):
            raise PackError(f"refusing a pack called {pack_id!r} {version!r}")
        dest = base / pack_id / version
        try:
            if dest.exists():
                # The manifest first: from here on readers skip the folder
                (dest / "pack.json").unlink(missing_ok=True)
                shutil.rmtree(dest)
        except OSError as e:
            raise PackError(f"cannot install {pack_id}: {e} (is it in "
                            "use? stop the board running from it)") from None
        try:
            dest.mkdir(parents=True)
            for info in members:
                if info.filename != "pack.json":
                    z.extract(info, dest)
            (dest / "pack.json").write_bytes(z.read("pack.json"))
        except OSError as e:
            shutil.rmtree(dest, ignore_errors=True)
            raise PackError(f"cannot install {pack_id}: {e}") from None
    return m


def _fetch(entry: dict, index: dict, dest: Path,
           progress: Callable[[int, int], None] | None) -> None:
    url = _pack_url(entry, index)
    digest = hashlib.sha256()
    done, total = 0, entry["download"]
    with open(dest, "wb") as f:
        if _is_url(url):
            source = _open(url)
        else:
            base = Path(index.get("source", ".")).parent
            try:
                source = open(base / url, "rb")
            except OSError as e:
                raise PackError(f"cannot read {base / url}: {e}") from None
        with source as r:
            while True:
                try:
                    chunk = r.read(CHUNK)
                except OSError as e:
                    raise PackError(f"download of {entry['id']} failed: "
                                    f"{e}") from None
                if not chunk:
                    break
                done += len(chunk)
                if done > total:
                    raise PackError(f"{entry['id']}: larger than the index "
                                    "says")
                digest.update(chunk)
                f.write(chunk)
                if progress:
                    progress(done, total)
    if digest.hexdigest() != entry["sha256"]:
        raise PackError(f"{entry['id']}: the download does not match the "
                        "index (sha256)")


def offers() -> list[dict]:
    """What the last index has that is not here, for the page: each with the
    download it comes to with what it needs, or why it cannot be had."""
    index = cached_index()
    if not index:
        return []
    here = {m["id"] for m in installed()}
    found = []
    for pack_id in sorted({e.get("id") for e in index["packs"]} - here):
        entries = _candidates(index, pack_id)
        # A family comes with its boards; a source pack is for whoever asks
        if not entries or entries[0]["kind"] in ("family", "source"):
            continue
        entry = entries[0]
        offer = {k: entry[k] for k in ("id", "kind", "version") if k in entry}
        offer["title"] = entry.get("title") or pack_id
        offer["fidelity"] = entry.get("fidelity", {}).get(pack_id, {}) \
            .get("level")
        try:
            offer["download"] = sum(e["download"]
                                    for e in plan([pack_id], index))
        except PackError as e:
            offer["blocked"] = str(e)
        found.append(offer)
    return found


Progress = Callable[[dict, int, int], None]


def install(ids: Iterable[str], index: dict | None = None,
            force: bool = False,
            progress: Progress | None = None) -> list[dict]:
    """Install @ids and what they need; returns the entries installed.
    Nothing is unpacked until everything has downloaded and matched."""
    index = index or read_index()
    todo = plan(list(ids), index, force)
    if not todo:
        return []
    home().mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".fetch-", dir=home()) as tmp:
        files = []
        for entry in todo:
            dest = Path(tmp) / f"{entry['id']}.zip"
            step = (lambda e: lambda d, t: progress(e, d, t))(entry) \
                if progress else None
            _fetch(entry, index, dest, step)
            files.append((dest, entry))
        for dest, entry in files:
            unpack(dest, entry)
    changed()
    return todo


def dependents(pack_id: str) -> list[str]:
    """Installed packs that need @pack_id."""
    return [m["id"] for m in installed()
            if pack_id in m.get("requires", {}) and m["id"] != pack_id]


def remove(pack_id: str, force: bool = False) -> bool:
    """Remove every version of @pack_id from home(). False: there was none."""
    if not force:
        users = dependents(pack_id)
        if users:
            raise PackError(f"{', '.join(users)} need{'s' if len(users) == 1 else ''} "
                            f"{pack_id}; remove {'it' if len(users) == 1 else 'them'} first")
    folder = home() / pack_id
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]*", pack_id) or not folder.is_dir():
        return False
    try:
        shutil.rmtree(folder)
    except OSError as e:
        raise PackError(f"cannot remove {pack_id}: {e} (is it in use? stop "
                        "the board running from it)") from None
    changed()
    return True


def bundle(ids: Iterable[str], out: Path, index: dict | None = None,
           progress: Progress | None = None) -> list[dict]:
    """Write @ids and everything they need to one offline file, whatever is
    installed here, for a laptop or a CI container with no network."""
    index = index or read_index()
    todo: list[dict] = []
    seen: set[str] = set()

    def add(pack_id: str, wanted_by: str | None) -> None:
        if pack_id == "core" or pack_id in seen:
            return
        entries = _candidates(index, pack_id)
        if not entries:
            names = f" ({wanted_by} needs it)" if wanted_by else ""
            raise PackError(f"no pack {pack_id} for {platform_tag()}{names}")
        seen.add(pack_id)
        for dep in sorted(entries[0].get("requires", {})):
            add(dep, pack_id)
        todo.append(entries[0])

    for pack_id in ids:
        add(pack_id, None)
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="pp-bundle-") as tmp, \
            zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as z:
        z.writestr("bundle.json", json.dumps(
            {"format": INDEX_FORMAT, "packs": todo}, indent=1))
        for entry in todo:
            dest = Path(tmp) / f"{entry['id']}.zip"
            step = (lambda e: lambda d, t: progress(e, d, t))(entry) \
                if progress else None
            _fetch(entry, index, dest, step)
            z.write(dest, f"packs/{entry['id']}.zip")
            dest.unlink()
    return todo


def import_bundle(path_: Path) -> list[dict]:
    """Install a file bundle() wrote, with no network."""
    try:
        z = zipfile.ZipFile(path_)
    except (zipfile.BadZipFile, OSError) as e:
        raise PackError(f"{path_} is not a bundle: {e}") from None
    with z, tempfile.TemporaryDirectory(prefix="pp-bundle-") as tmp:
        try:
            todo = json.loads(z.read("bundle.json").decode("utf-8"))["packs"]
        except (KeyError, ValueError):
            raise PackError(f"{path_} is not a bundle") from None
        names = set(z.namelist())
        files = []
        for entry in todo:
            name = f"packs/{entry['id']}.zip"
            if name not in names or "/" in entry["id"] or "\\" in entry["id"]:
                raise PackError(f"{path_} has no {entry['id']}")
            dest = Path(tmp) / f"{entry['id']}.zip"
            digest = hashlib.sha256()
            with z.open(name) as src, open(dest, "wb") as f:
                while chunk := src.read(CHUNK):
                    digest.update(chunk)
                    f.write(chunk)
            if digest.hexdigest() != entry["sha256"]:
                raise PackError(f"{entry['id']}: damaged in {path_} (sha256)")
            files.append((dest, entry))
        for dest, entry in files:
            unpack(dest, entry)
    changed()
    return todo
