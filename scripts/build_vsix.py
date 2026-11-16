# Copyright (c) 2026 Clifford Swartz.
"""Build the packs and the platform VSIX (win32-x64): the VS Code extension
with a slim engine, so installing it is all a user does and the rest comes
when it is needed (docs/design/packs.md).

vscode/engine/ (staged here, not in git):
  python/       the python.org embeddable Python, with aiohttp
  app/          the core pack: tools/pp, tools/pp_web, tools/pp_analog
                (ngspice is not bundled: without it a bench with a capacitor
                stays on the DC solve)
  app/packs/    the packs it carries (tools/pp/packs.py BUNDLED, and what they
                need); --full carries them all

build/ (not in git):
  pack-stage/<id>/  what each pack holds that is not in the repository: QEMU,
                    gdb, the MCP server's wheels, Renode; and the source packs
                    qemu-src and debug-src (the QEMU release and the MSYS2
                    source packages), with each binary's record of what it
                    was built from (packs.STAMP)
  packs/            every pack as a zip, and packs.json, the index; a release
                    of these is what users download from

Licences come from licences/inventory.yaml (tools/pp/licences.py): every pack
and the VSIX carry THIRD-PARTY-NOTICES.txt, the licence texts their parts ask
for (LICENSES/) and, with GPL or LGPL parts, SOURCE-OFFER.txt; a file the
inventory does not cover stops the build.

Every board's demo and every template's firmware must be built.

  py scripts/build_vsix.py [--qemu C:/pp/pp-qemu] [--renode DIR] [--full]
                           [--skip-package]
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools import store                 # noqa: E402
from tools.pp import licences, packs    # noqa: E402

SMOKE_KIT = "atsamd21-xpro"
EXT = ROOT / "vscode"
STAGE = EXT / "engine"
PACK_STAGE = ROOT / "build" / "pack-stage"
PACKS = ROOT / "build" / "packs"
CACHE = Path.home() / ".cache" / "pp-vsix"
PYTHON = "3.12.10"
PY_TAG = "312"
WHEELS = ["aiohttp==3.13.5", "pyserial==3.5", "PyYAML==6.0.3"]
ASSISTANT_WHEELS = ["mcp==2.3.0"]
MSYS2 = Path(os.environ.get("PP_MSYS2_ROOT", "C:/msys64"))
# Not needed at run time: art and catalog tools, notes
SKIP = shutil.ignore_patterns("__pycache__", "*.pyc", "make_art.py",
                              "render_click.py", "dxf_pads.py",
                              "compose_carrier.py", "recolor_board.py", "gerber_art.py",
                              "render_art.py",
                              "*.md")


def log(msg: str) -> None:
    print(f"[vsix] {msg}", flush=True)


def fetch(url: str) -> Path:
    CACHE.mkdir(parents=True, exist_ok=True)
    dest = CACHE / url.rsplit("/", 1)[1]
    if not dest.is_file():
        log(f"download {url}")
        tmp = dest.with_suffix(".part")
        with urllib.request.urlopen(url) as r, open(tmp, "wb") as f:
            shutil.copyfileobj(r, f)
        tmp.replace(dest)
    return dest


def stage_python() -> None:
    out = STAGE / "python"
    zip_path = fetch(f"https://www.python.org/ftp/python/{PYTHON}/"
                     f"python-{PYTHON}-embed-amd64.zip")
    with zipfile.ZipFile(zip_path) as z:
        z.extractall(out)
    # The embeddable Python ignores PYTHONPATH and site-packages unless
    # its ._pth file names them
    (out / f"python{PY_TAG}._pth").write_text(
        f"python{PY_TAG}.zip\n.\nLib/site-packages\n../app\nimport site\n",
        encoding="ascii")
    pip_install(WHEELS, out / "Lib" / "site-packages")


def pip_install(wheels: list[str], site: Path) -> None:
    log("install " + " ".join(wheels))
    subprocess.run([sys.executable, "-m", "pip", "install", "--quiet",
                    "--target", str(site), "--platform", "win_amd64",
                    "--python-version", PYTHON.rsplit(".", 1)[0],
                    "--implementation", "cp", "--only-binary=:all:",
                    *wheels], check=True)


def stage_assistant() -> None:
    """The MCP server's wheels, less what the core's Python already has (it
    comes first on the path)."""
    site = PACK_STAGE / "assistant" / "site-packages"
    pip_install(ASSISTANT_WHEELS, site)
    core = STAGE / "python" / "Lib" / "site-packages"
    for name in {p.name for p in core.iterdir()}:
        path = site / name
        if path.is_dir():
            shutil.rmtree(path)
        elif path.exists():
            path.unlink()


def stage_app() -> None:
    app = STAGE / "app"
    firmware = bundled_firmware()
    missing = [f for f in firmware if not (ROOT / f).is_file()]
    if missing:
        raise SystemExit("not built (a board or template would run "
                         "something else):\n  " + "\n  ".join(missing))
    core = next(p for p in packs.inventory() if p.kind == "core")
    for f in core.files:
        (app / f).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / f, app / f)
    (app / "pack.json").write_text(json.dumps(
        core.manifest(packs.release_version()), indent=1), encoding="utf-8")


def bundled_firmware() -> list[str]:
    """The ELFs the engine runs on its own: each board's demo and each
    template's firmware (paths from the project root, as the engine
    resolves them). Without its ELF a template quietly runs the board's
    demo instead."""
    web = ROOT / "tools" / "pp_web"
    elfs = [json.loads(b.read_text(encoding="utf-8")).get("demo_elf")
            for b in sorted((web / "boards").glob("*/board.json"))]
    elfs += [t.get("firmware") for t in json.loads(
        (web / "templates.json").read_text(encoding="utf-8"))]
    return sorted({f for f in elfs if f})


def msys(cmd: str) -> str:
    env = dict(os.environ, MSYSTEM="UCRT64", CHERE_INVOKING="1")
    return subprocess.run([str(MSYS2 / "usr" / "bin" / "bash.exe"), "-lc",
                           cmd], env=env, check=True, capture_output=True,
                          text=True).stdout


def msys2_packages(files: list[Path]) -> dict[str, str]:
    """MSYS2 package -> version, of each of @files (in ucrt64/bin)."""
    out = msys("pacman -Qo " + " ".join(
        f"'/ucrt64/bin/{f.name}'" for f in files))
    found = {}
    for line in out.splitlines():
        m = re.search(r" is owned by (\S+) (\S+)$", line.strip())
        if m:
            found[m[1]] = m[2]
    if len(found) == 0:
        raise SystemExit(f"pacman knows none of {[f.name for f in files]}")
    return dict(sorted(found.items()))


def write_stamp(folder: Path, stamp: dict) -> None:
    (folder / packs.STAMP).write_text(json.dumps(stamp, indent=1),
                                      encoding="utf-8")


def stage_qemu(src: Path) -> None:
    """Each QEMU a pack of its own, with the DLLs it links beside it, and
    what it was built from: the patch series (from its git describe and the
    checkout @src) and the MSYS2 packages of the DLLs."""
    ucrt = MSYS2 / "ucrt64" / "bin"
    env = dict(os.environ, PATH=str(ucrt) + os.pathsep +
               os.environ.get("PATH", ""))
    for target, build, exe in (("arm", "build", "qemu-system-arm.exe"),
                               ("avr", "build-avr", "qemu-system-avr.exe"),
                               ("mips", "build-mips",
                                "qemu-system-mipsel.exe"),
                               ("pic16", "build-pic16",
                                "qemu-system-pic16.exe"),
                               ("pic18", "build-pic18",
                                "qemu-system-pic18.exe"),
                               ("pic24", "build-pic24",
                                "qemu-system-pic24.exe")):
        binary = src / build / exe
        if not binary.is_file():
            binary = src / "build" / exe
        if not binary.is_file():
            raise SystemExit(f"{binary} not built")
        out = PACK_STAGE / f"qemu-{target}" / "qemu"
        out.mkdir(parents=True)
        subprocess.run([str(ucrt / "strip.exe"), "-o", str(out / exe),
                        str(binary)], check=True)
        dlls = ucrt_dlls(binary)
        for dll in dlls:
            shutil.copy2(ucrt / dll, out / dll)
        stamp = packs.qemu_built_from(binary, src, env)
        stamp["packages"] = msys2_packages([ucrt / d for d in dlls])
        write_stamp(out.parent, stamp)
        log(f"qemu-{target}: {len(dlls)} DLLs, {stamp['describe']}, "
            f"series {stamp['series']['sha256'][:12]}")


def ucrt_dlls(binary: Path) -> list[str]:
    out = []
    for line in msys(f"ldd '{binary.as_posix()}'").splitlines():
        m = re.match(r"\s*(\S+\.dll) => /ucrt64/bin/", line, re.I)
        if m:
            out.append(m.group(1))
    return out


def stage_gdb() -> None:
    """MSYS2's gdb-multiarch (Arm and AVR) in its own prefix: gdb finds
    its Python (lib/python3.14) and data directory (share/gdb) relative to
    bin/, so the layout must stay."""
    portable = os.environ.get("PP_GDB_ROOT")
    if portable:
        source = Path(portable)
        if not (source / "bin" / "gdb-multiarch.exe").is_file():
            raise SystemExit(f"invalid PP_GDB_ROOT: {source}")
        # Its record of the MSYS2 packages it holds, as write_stamp() makes
        if not (source / packs.STAMP).is_file():
            raise SystemExit(f"PP_GDB_ROOT: no {packs.STAMP} saying which "
                             "MSYS2 packages it holds (its source)")
        shutil.copytree(source, PACK_STAGE / "debug" / "gdb",
                        ignore=shutil.ignore_patterns(packs.STAMP))
        shutil.copy2(source / packs.STAMP, PACK_STAGE / "debug" / packs.STAMP)
        log("gdb: staged portable build")
        return
    ucrt = MSYS2 / "ucrt64"
    out = PACK_STAGE / "debug" / "gdb"
    (out / "bin").mkdir(parents=True)
    exe = ucrt / "bin" / "gdb-multiarch.exe"
    subprocess.run([str(ucrt / "bin" / "strip.exe"), "-o",
                    str(out / "bin" / exe.name), str(exe)], check=True)
    dlls = ucrt_dlls(exe)
    for dll in dlls:
        shutil.copy2(ucrt / "bin" / dll, out / "bin" / dll)
    pyver = next(d for d in dlls if d.startswith("libpython"))[9:-4]
    shutil.copytree(ucrt / "lib" / f"python{pyver}",
                    out / "lib" / f"python{pyver}",
                    ignore=shutil.ignore_patterns(
                        "test", "tests", "idlelib", "tkinter", "turtledemo",
                        "ensurepip", "site-packages", "lib2to3",
                        "__pycache__", "config-*", "pydoc_data", "*.a"))
    shutil.copytree(ucrt / "share" / "gdb", out / "share" / "gdb")
    write_stamp(PACK_STAGE / "debug", {"packages": msys2_packages(
        [exe] + [ucrt / "bin" / d for d in dlls])})
    log(f"gdb: gdb-multiarch, {len(dlls)} DLLs, Python {pyver}")


def stage_sources() -> None:
    """The source packs: each component the licence inventory says a
    source pack carries, fetched from its source address (QEMU's release
    tarball at the top, MSYS2 source packages in msys2/)."""
    inv = licences.load(ROOT)
    for pack in (p for p in packs.inventory() if p.kind == "source"):
        out = PACK_STAGE / pack.id
        out.mkdir(parents=True, exist_ok=True)
        for c in inv.components:
            if pack.id not in c.source_in or \
                    not c.source.endswith((".tar.xz", ".tar.zst")):
                continue
            src = fetch(c.source)
            dest = out / ("msys2" if "msys2.org" in c.source else "") / \
                src.name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)
        log(f"{pack.id}: {sum(1 for _ in out.rglob('*.tar.*'))} source "
            "archives")


def stage_renode(src: Path | None, cores: Path | None = None) -> None:
    """The portable Renode build, unpacked; without one the pack is left
    out. @cores: CPU cores built from tlib for the twin's own architectures
    (translate-<arch>-<endian>.so, playbooks/renode-cores.md), added to its
    platform-lib, where Renode loads a core by its CPU's Architecture."""
    if src is None or not (src / "renode.exe").is_file():
        log("renode: no portable build, pack left out")
        return
    dest = PACK_STAGE / "renode" / "renode"
    shutil.copytree(src, dest)
    added = []
    for so in sorted(cores.glob("translate-*.so")) if cores else []:
        lib = next(iter(sorted(dest.glob("platform-lib/*/"))), None)
        if lib is None:
            break
        shutil.copy2(so, lib / so.name)
        added.append(so.name)
    # Our C# models, compiled once by the staged Renode: an install loads
    # them, it never compiles (tools/pp_renode/assembly.py)
    from tools.pp_renode import assembly
    dll = assembly.build(dest / "renode.exe",
                         PACK_STAGE / "renode" / assembly.PACKED)
    log(f"renode: {src.name}" + (f", cores {', '.join(added)}" if added else "")
        + f", models {dll.name} ({dll.stat().st_size / 2**20:.1f} MiB)")


def default_renode() -> Path | None:
    found = sorted(Path("C:/pp/renode").glob("*/renode.exe"), reverse=True)
    return found[0].parent if found else None


def carried(index: dict, full: bool) -> list[dict]:
    """The packs the VSIX carries: what was asked for and what that needs."""
    # Source packs stay downloads: SOURCE-OFFER.txt says where they are
    entries = {e["id"]: e for e in index["packs"] if e["kind"] != "source"}
    if full:
        return list(entries.values())
    chosen: dict[str, dict] = {}

    def add(pack: str) -> None:
        if pack != "core" and pack not in chosen:
            chosen[pack] = entries[pack]
            for dep in entries[pack]["requires"]:
                add(dep)

    for pack in packs.BUNDLED:
        add(pack)
    return list(chosen.values())


def stage_packs(full: bool, qemu_src: Path) -> dict:
    """Build every pack and unpack those the VSIX carries."""
    if PACKS.exists():
        shutil.rmtree(PACKS)
    os.environ.setdefault("PP_QEMU_SRC", str(qemu_src))
    index = packs.build(PACKS, PACK_STAGE)
    if [s for s in index["skipped"] if s != "renode"]:
        raise SystemExit(f"not staged: {index['skipped']}")
    size = sum(e["download"] for e in index["packs"])
    log(f"{len(index['packs'])} packs in {PACKS}, {size / 2**20:.0f} MiB")
    base = STAGE / "app" / "packs"
    base.mkdir()
    bundled = carried(index, full)
    for entry in bundled:
        store.unpack(PACKS / entry["url"], entry, base)
    log(f"the VSIX carries {len(bundled)} packs, "
        f"{sum(e['download'] for e in bundled) / 2**20:.0f} MiB zipped")
    return index


# What a pack or the VSIX gets from the build, not from a component
GENERATED = (licences.NOTICES, licences.OFFER, "pack.json", "BUILD.txt")


def vsix_part(member: str, kinds: dict[str, str]) -> tuple[str, str, str] | None:
    """(pack, kind, path in it) of VSIX member @member, or None for the
    notices the build writes; @kinds: pack id -> kind."""
    rel = member.removeprefix("extension/")
    if rel in GENERATED or rel.startswith("LICENSES/"):
        return None
    m = re.match(r"engine/app/packs/([^/]+)/[^/]+/(.+)", rel)
    if m:
        if m[2] in GENERATED or m[2].startswith("LICENSES/"):
            return None
        return m[1], kinds.get(m[1], "?"), m[2]
    if rel.startswith("engine/app/"):
        return "core", "core", rel[len("engine/app/"):]
    if rel.startswith("engine/python/"):
        return "python", "python", member
    return "vsix", "vsix", member


def vsix_terms(members: dict[str, Path], index: dict) -> licences.Terms:
    """The licences of the VSIX's @members (member -> file on disk)."""
    kinds = {e["id"]: e["kind"] for e in index["packs"]}
    parts: dict[tuple[str, str], dict[str, Path]] = {}
    for member, path in members.items():
        part = vsix_part(member, kinds)
        if part:
            parts.setdefault(part[:2], {})[part[2]] = path
    found = []
    for (pack, kind), files in sorted(parts.items()):
        found.append(licences.terms(pack, kind, sorted(files),
                                    lambda p, f=files: f[p].read_bytes(),
                                    ROOT))
    return licences.merge("vsix", found)


def staged_members() -> dict[str, Path]:
    """What vsce will put in the VSIX, as its members: the extension
    folder less .vscodeignore's patterns."""
    ignore = [line.strip() for line in (EXT / ".vscodeignore")
              .read_text(encoding="utf-8").splitlines()
              if line.strip() and not line.startswith("#")]
    out = {}
    for p in sorted(EXT.rglob("*")):
        rel = p.relative_to(EXT).as_posix()
        if p.is_file() and not any(fnmatch.fnmatch(rel, g) or
                                   fnmatch.fnmatch(rel, g.rstrip("*/") + "/*")
                                   for g in ignore + VSIX_IGNORE):
            out[f"extension/{rel}"] = p
    return out


# Not in the VSIX either (vsce leaves them out on its own)
VSIX_IGNORE = ["package-lock.json", ".gitignore", ".vscodeignore",
               "node_modules/**", "src/**", "test/**"]


def write_vsix_notices(index: dict) -> licences.Terms:
    """The VSIX's LICENSE.txt (the project's, which vsce wants), and the
    notices of everything it carries: THIRD-PARTY-NOTICES.txt, LICENSES/
    and SOURCE-OFFER.txt beside package.json."""
    for old in [EXT / "LICENSES", *(EXT / n for n in GENERATED[:2])]:
        if old.is_dir():
            shutil.rmtree(old)
        elif old.exists():
            old.unlink()
    shutil.copyfile(ROOT / "LICENSE", EXT / "LICENSE.txt")
    t = vsix_terms(staged_members(), index)
    if t.unmatched:
        raise SystemExit("no licence in licences/inventory.yaml for:\n  " +
                         "\n  ".join(t.unmatched[:20]))
    version = packs.release_version()
    sources = {e["id"]: f"pack '{e['id']}' {e['version']} ({e['url']})"
               for e in index["packs"] if e["kind"] == "source"}
    title = f"Peripheral Pretender VS Code extension {version}"
    (EXT / licences.NOTICES).write_text(
        licences.notices(title, t, ROOT, sources), encoding="utf-8")
    offer = licences.source_offer(title, t, ROOT, sources)
    if offer:
        (EXT / licences.OFFER).write_text(offer, encoding="utf-8")
    for rel, data in licences.notice_files(t, ROOT).items():
        (EXT / rel).parent.mkdir(parents=True, exist_ok=True)
        (EXT / rel).write_bytes(data)
    log(f"VSIX licences: {', '.join(t.ids)}")
    return t


def check_vsix(vsix: Path, index: dict) -> None:
    """Every member of the built VSIX is covered by the licence inventory,
    and its notices are in it."""
    with zipfile.ZipFile(vsix) as z:
        names = z.namelist()
        kinds = {e["id"]: e["kind"] for e in index["packs"]}
        missing = [n for n in names if n.startswith("extension/") and
                   (part := vsix_part(n, kinds)) and not
                   licences.load(ROOT).covering(*part)]
    need = [f"extension/{n}" for n in ("LICENSE.txt", licences.NOTICES)]
    absent = [n for n in need if n not in names]
    if missing or absent:
        raise SystemExit(f"{vsix.name}: no licence for {missing[:10]}; "
                         f"missing {absent}")


def smoke_shared_spi(binary: Path, env: dict) -> None:
    """A bare-chip product must support two Clicks sharing one SPI host."""
    machine = ("pic32cm1216mc00048-chip,wired="
               "ext1=oledc:cs.PA17:int.PB02:mosi.PA18:pwm.PB10:rst.PA20:sck.PA19/"
               "ext2=rotaryr:an.PA08:cs.PA15:int.PA28:miso.PA16:mosi.PA18:pwm.PB22:rst.PA10:sck.PA19")
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    instance = "pp-shared-spi-smoke-" + uuid.uuid4().hex
    proc = subprocess.Popen([str(binary), "-name", instance, "-M", machine, "-S", "-display", "none",
                             "-serial", "null", "-monitor", "none", "-qmp",
                             f"tcp:127.0.0.1:{port},server=on,wait=off"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, env=env)
    try:
        deadline = time.monotonic() + 15
        while True:
            if proc.poll() is not None:
                raise SystemExit("shared-SPI product smoke test: " + proc.stderr.read().decode(errors="replace"))
            try:
                connection = socket.create_connection(("127.0.0.1", port), 1)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise SystemExit("shared-SPI product smoke test: QMP did not open")
                time.sleep(0.05)
        with connection:
            connection.settimeout(5)
            with connection.makefile("rwb") as stream:
                assert "QMP" in json.loads(stream.readline())
                def command(name: str, ident: int, **arguments):
                    stream.write(json.dumps({"execute": name, "id": ident, "arguments": arguments}).encode() + b"\n")
                    stream.flush()
                    while True:
                        response = json.loads(stream.readline())
                        if response.get("id") == ident:
                            if "error" in response:
                                raise SystemExit("shared-SPI product smoke test: " + str(response["error"]))
                            return response.get("return")
                command("qmp_capabilities", 1)
                assert command("query-name", 2).get("name") == instance, "QMP belongs to another process"
                children = command("qom-list", 3, path="/machine")
                assert {"ext1-click", "ext2-click"} <= {c["name"] for c in children}
                stream.write(b'{"execute":"quit"}\n')
                stream.flush()
                assert proc.wait(timeout=5) == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)


def smoke(full: bool) -> None:
    """The staged engine imports, and its QEMU starts, with no MSYS2 or
    system Python in sight; then what a user does, from the packs just built:
    a board, the debugger and the assistant, fetched and working."""
    env = {k: v for k, v in os.environ.items()
           if k.upper() not in ("PATH", "PYTHONPATH", "PP_QEMU", "PP_QEMU_SRC",
                                "PP_QEMU_AVR", "PP_MSYS2_BIN")}
    env["PATH"] = os.environ.get("SystemRoot", "C:/Windows") + "/System32"
    home = Path(tempfile.mkdtemp(prefix="pp-smoke-"))
    # PP_MSYS2_BIN: nowhere, or qemu_env() puts this machine's MSYS2 on the
    # path and a DLL missing from a pack goes unseen
    env.update(PYTHONNOUSERSITE="1", PP_PACKS=str(home),
               PP_PACK_INDEX=str(PACKS / "packs.json"),
               PP_MSYS2_BIN=str(home / "no-msys2"))
    python = str(STAGE / "python" / "python.exe")
    smoke_shared_spi(STAGE / "app/packs/qemu-arm" / packs.release_version()
                     / "qemu/qemu-system-arm.exe", env)

    def run(*args: str) -> str:
        r = subprocess.run([python, *args], cwd=STAGE / "app", env=env,
                           capture_output=True, text=True)
        if r.returncode:
            raise SystemExit(f"smoke test: {' '.join(args)[:60]}: {r.stderr}")
        return r.stdout

    code = ("import aiohttp, tools.pp_web.server as s; "
            "from tools.pp.qemu import find_qemu, qemu_env; "
            "from tools.pp.trace import machine_has_trace; "
            "import subprocess; "
            "q = find_qemu(None, 'arm'); "
            "r = subprocess.run([str(q), '-machine', 'help'], env=qemu_env(), "
            "capture_output=True, text=True); "
            "assert 'pic32cm-mc00-cpro' in r.stdout, r.stderr; "
            "assert machine_has_trace(q, 'pic32cm-mc00-cpro', qemu_env()); "
            "q = find_qemu(None, 'avr'); "
            "r = subprocess.run([str(q), '-machine', 'help'], env=qemu_env(), "
            "capture_output=True, text=True); "
            "assert 'avr64ea48-cnano' in r.stdout, r.stderr; "
            "assert machine_has_trace(q, 'avr64ea48-cnano', qemu_env()); "
            "assert s.board_list(); "
            "print('ok')")
    run("-c", code)
    if full:
        return
    run("-m", "tools.pp", "packs", "install", "debug", "assistant", "samd2x",
        SMOKE_KIT)
    run("-c", "import tools.pp_mcp.server")
    gdb = subprocess.run(
        [run("-m", "tools.pp", "packs", "find",
             "gdb/bin/gdb-multiarch.exe").strip(), "-q", "-batch",
         "-ex", "python import gdb; print('gdb', gdb.VERSION)",
         "-ex", "set architecture avr", "-ex", "set architecture arm"],
        env=env, capture_output=True, text=True)
    assert gdb.returncode == 0 and "gdb " in gdb.stdout, gdb.stderr
    board = json.loads((ROOT / "tools" / "pp_web" / "boards" / SMOKE_KIT /
                        "board.json").read_text(encoding="utf-8"))
    r = subprocess.run(
        [python, "-m", "tools.pp", "run",
         run("-m", "tools.pp", "packs", "find", board["demo_elf"]).strip(),
         "--machine", board["machine"], "--timeout", "3"],
        cwd=STAGE / "app", env=env, capture_output=True, text=True)
    assert "PP blinky" in r.stdout, r.stdout + r.stderr
    shutil.rmtree(home, ignore_errors=True)
    log("smoke test: engine, both QEMUs, a downloaded kit, gdb and the MCP "
        "server start standalone")


def package() -> Path:
    """vsce package: with the LICENSE.txt write_vsix_notices() put there,
    vsce takes it as the extension's licence, and its licence check
    stays on."""
    npm = shutil.which("npm") or "npm"
    if not (EXT / "node_modules").is_dir():
        subprocess.run([npm, "install", "--no-audit", "--no-fund"], cwd=EXT,
                       check=True, shell=sys.platform == "win32")
    subprocess.run([npm, "run", "compile"], cwd=EXT, check=True,
                   shell=sys.platform == "win32")
    subprocess.run([npm, "run", "package"], cwd=EXT, check=True,
                   shell=sys.platform == "win32")
    version = json.loads((EXT / "package.json").read_text())["version"]
    return EXT / f"peripheral-pretender-win32-x64-{version}.vsix"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--qemu", type=Path,
                    default=Path(os.environ.get("PP_QEMU_SRC") or
                                 ROOT.parent / "pp-qemu"),
                    help="pp-qemu checkout with build/ and build-avr/")
    ap.add_argument("--renode", type=Path, default=default_renode(),
                    help="unpacked portable Renode build (default: the "
                         "newest in C:/pp/renode)")
    ap.add_argument("--renode-cores", type=Path, default=None,
                    help="folder of tlib cores built for Renode "
                         "(translate-avr-le.so, ...; playbooks/renode-cores.md)")
    ap.add_argument("--full", action="store_true",
                    help="carry every pack, for use with no network")
    ap.add_argument("--skip-package", action="store_true",
                    help="stage and smoke-test the engine only")
    args = ap.parse_args(argv)
    if sys.platform != "win32":
        raise SystemExit("only the win32-x64 VSIX is built so far")
    for folder in (STAGE, PACK_STAGE):
        if folder.exists():
            shutil.rmtree(folder)
    STAGE.mkdir(parents=True)
    PACK_STAGE.mkdir(parents=True)
    stage_python()
    stage_assistant()
    stage_app()
    stage_qemu(args.qemu)
    stage_gdb()
    stage_renode(args.renode, args.renode_cores)
    stage_sources()
    index = stage_packs(args.full, args.qemu)
    write_vsix_notices(index)
    smoke(args.full)
    if not args.skip_package:
        vsix = package()
        check_vsix(vsix, index)
        log(f"{vsix} ({vsix.stat().st_size / 2**20:.1f} MiB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
