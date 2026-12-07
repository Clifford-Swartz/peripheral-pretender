# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Packs: the engine, the boards, the Clicks and the tools as units that
install on their own (docs/design/packs.md). This makes them, from a
checkout; tools/store.py installs and reads them.

``inventory()`` lists the packs a checkout makes and what each holds:
repository files (paths from the root, as the engine resolves them) and
build products that are staged elsewhere (QEMU, gdb, wheels, Renode). Engine
packs ask their QEMU binary which machines and Click models it has.
``build()`` writes each as a zip, and the index that lists them.

    py -m tools.pp packs [--json] [--write DIR] [--no-qemu]
    py -m tools.pp packs build OUT [--stage DIR] [--only ID ...]
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import re
import subprocess
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from .. import store
from . import kits, licences
from .qemu import TARGETS, QemuNotFound, exe_name, find_qemu, list_chips, \
    list_machines, machine_target, qemu_env, qemu_version

ROOT = Path(__file__).resolve().parents[2]
WEB = ROOT / "tools" / "pp_web"

KINDS = ("core", "engine", "family", "board", "clicks", "tool", "source")
FIDELITY = ("silicon", "datasheet", "estimated")
CLICK_CATEGORIES = ("display", "sensor", "input", "actuator", "wireless",
                    "interface")
# Device (devices/<device>.json) -> family pack, as MPLAB's DFPs group them
FAMILIES = {
    "pic32cm1216mc00032": "pic32cm-mc",
    "pic32cm1216mc00048": "pic32cm-mc",
    "pic32cm5164jh01048": "pic32cm-jh",
    "pic32cm5164jh01100": "pic32cm-jh",
    "pic32cm6408jh00064": "pic32cm-jh",
    "atsamc21j18a": "samc2x",
    "atsamc21n18a": "samc2x",
    "atsame54p20a": "same5x",
    "pic32cx1025sg41128": "same5x",
    "pic32cx1025sg61128": "same5x",
    "atsaml21j18b": "saml2x",
    "atsaml22n18a": "saml2x",
    "atsamr34j18b": "samr3x",
    "wlr089u0": "wlr089",
    "atmega4809": "atmega0",
    "avr128da48": "avr-da",
    "avr128db48": "avr-db",
    "avr64dd32": "avr-dd",
    "attiny1607": "tinyavr",
    "attiny3217": "tinyavr",
    "attiny3227": "tinyavr",
    "avr32sd32": "avr-sd",
    "avr32la32": "avr-la",
    "attiny817": "tinyavr",
    "atsamd21j18a": "samd2x",
    "atsamd21g17d": "samd2x",
    "atsamd20j18": "samd2x",
    "atsamd11d14am": "samd2x",
    "atsamda1j16b": "samd2x",
    "atsamr21g18a": "samd2x",
    "atsamd21g18a": "samd2x",
    "atsamha1g17ab": "samd2x",
    "pic32cm3204gv00064": "pic32cm-gv",
    "atsamv71q21b": "samv71",
    "atsame70q21b": "same70",
    "pic32cz2051ca70144": "pic32cz-ca70",
    "atsamg55j19": "samg55",
    "pic32ck2051gc01144": "pic32c",
    "pic32ck2051sg01144": "pic32c",
    "pic32cz8110ca80208": "pic32c",
    "pic32cz8110ca90208": "pic32c",
    "pic32cz4010ca91208": "pic32c",
    "wbz451": "wbz45",
    "wbz450": "wbz45",
    "wbz451h": "wbz45",
    "wbz351": "wbz35",
    "pic32wm_bz6204": "pic32wm-bz6",
    "atsaml10e16a": "saml1x",
    "pic32cm5164le00100": "pic32cm-lx",
    "atsaml11e16a": "saml1x",
    "pic32cm5164ls00100": "pic32cm-lx",
    "pic32cm5164ls60100": "pic32cm-lx",
    "pic32cm5164ls00048": "pic32cm-lx",
    "pic32cm5112sg00100": "pic32c",
    "pic32cm5112gc00100": "pic32c",
    "sam9x75d2g": "sam9x7",
    "sama7d65": "sama7d6",
    "sama7g54": "sama7g5",
    "pic32mx470f512h": "pic32mx",
    "pic16f15376": "pic16f1",
    "pic16f18076": "pic16f1",
    "pic16f17146": "pic16f1",
    "pic16f15276": "pic16f1",
    "pic24fj256ga705": "pic24f-ga",
    "pic24fj128ga204": "pic24f-ga",
    "pic24fj64gu205": "pic24f-gu",
    "dspic33ck64mc105": "dspic33ck-mc",
    "dspic33ck256mp508": "dspic33ck-mp",
    "pic32mm0064gpl036": "pic32mm",
    "avr64ea48": "avr-ea",
    "atsame51j20a": "same5x",
    "pic16f18446": "pic16f1",
    "pic16f15376": "pic16f1",
    "pic16f18076": "pic16f1",
    "pic16f17146": "pic16f1",
    "pic16f15276": "pic16f1",
    "pic18f57q43": "pic18-q",
    "pic18f47q10": "pic18-q",
    "pic18f47k42": "pic18-k42",
    "pic18f16q41": "pic18-q",
    "pic18f16q40": "pic18-q",
    "atsama5d27": "sama5d2",
    "atsama5d29": "sama5d2",
    "atsamd10d14am": "samd2x",
    "atsamha1e16ab": "samd2x",
    "atsamrh707f18a": "samrh7x",
    "atsamrh71f20c": "samrh7x",
    "cec1736_s0_2hw": "cec1736",
    "lan9255zmx020": "lan9255",
    "mpfs250t": "polarfire-soc",
    "pic32cm6408pl10048": "pic32cm-pl",
    "pic32cx2051mtc128": "pic32cx-mt",
    "pic32cx2051mtg128": "pic32cx-mt",
    "pic32cx2051mtsh128": "pic32cx-mt",
    "pic32mk0128mca048": "pic32mk",
    "pic32mk0512mcf100": "pic32mk",
    "pic32mk0512mcj064": "pic32mk",
    "pic32mk1024gpe100": "pic32mk",
    "pic32mk1024mcf100": "pic32mk",
    "pic32mk1024mcm100": "pic32mk",
    "pic32mm0256gpm064": "pic32mm",
    "pic32mx274f256d": "pic32mx",
    "pic32mx360f512l": "pic32mx",
    "pic32mx450f256l": "pic32mx",
    "pic32mx470f512l": "pic32mx",
    "pic32mx570f512l": "pic32mx",
    "pic32mx795f512l": "pic32mx",
    "pic32mz1025w104132": "pic32mz-w",
    "pic32mz2048efh144": "pic32mz-ef",
    "pic32mz2048efm144": "pic32mz-ef",
    "pic32mz2064daa288": "pic32mz-da",
    "pic32mz2064dag169": "pic32mz-da",
    "pic32mz2064dar176": "pic32mz-da",
    "pic32mz2064das169": "pic32mz-da",
    "pic32wm_bw1": "pic32wm-bw1",
    "pic32wm_bz3602": "pic32wm-bz3",
    "pic32wm_bz6602": "pic32wm-bz6",
    "pic64gx1000": "pic64gx",
    "sam9x60": "sam9x60",
    "sam9x60d1g": "sam9x60",
}
# Not needed at run time (build_vsix.py leaves them out too): art and
# catalog tools, notes
SKIP = ("__pycache__", "*.pyc", "make_art.py", "render_click.py",
        "dxf_pads.py", "compose_carrier.py", "recolor_board.py", "gerber_art.py",
        "render_art.py", "*.md")
# What QEMU's binaries are built from: upstream and the patches on it
QEMU_BASE = "v11.1.2"
# A binary pack's record of what it was built from, staged beside it by
# scripts/build_vsix.py (its content goes into pack.json "source")
STAMP = ".pp-source.json"
# Already compressed: stored as they are
STORED = (".xz", ".zst", ".gz", ".zip", ".bz2")
# Earliest engine that reads packs, and whose QEMU has the generic kits
CORE = ">=0.7"
ENGINE = ">=0.7"
# What the VSIX carries (scripts/build_vsix.py): the emulators and the boards
# checked against silicon, so it runs the moment it is installed, offline
BUNDLED = ("qemu-arm", "qemu-avr", "ev15n46a", "ev81x90a", "ev66e56a",
           "pykit")


@dataclass
class Pack:
    id: str
    kind: str
    requires: dict[str, str] = field(default_factory=dict)
    provides: dict[str, list[str]] = field(default_factory=dict)
    files: list[str] = field(default_factory=list)    # from the root
    built: list[str] = field(default_factory=list)    # staged by a build
    fidelity: dict[str, dict[str, str]] = field(default_factory=dict)
    notes: str = ""
    title: str = ""
    extra: dict = field(default_factory=dict)    # catalog entries it brings
    source: str = ""        # the source pack of its GPL and LGPL binaries

    def terms(self, root: Path = ROOT, built: list[str] | None = None,
              read=None) -> licences.Terms:
        """Its licences, from licences/inventory.yaml: of its files and
        @built (the build products staged for it); without @built, of what
        the inventory names for its build products."""
        if read is None:
            def read(p):
                return (root / p).read_bytes()
        return licences.terms(self.id, self.kind,
                              sorted(self.files) + list(built or []), read,
                              root,
                              declared=bool(self.built) and built is None)

    def manifest(self, version: str, root: Path = ROOT,
                 terms: licences.Terms | None = None) -> dict:
        """pack.json: what the pack is, needs and holds; sha256 and size
        over its repository files (build products are hashed when they
        are staged); its licences from licences/inventory.yaml."""
        digest, size = hashlib.sha256(), 0
        for f in sorted(self.files):
            fp = root / f
            if not fp.is_file() and f.endswith(".elf"):
                continue
            data = fp.read_bytes()
            digest.update(f.encode() + b"\0" + data)
            size += len(data)
        t = terms or self.terms(root)
        m = {"id": self.id, "kind": self.kind, "version": version,
             "requires": dict(sorted(self.requires.items())),
             "provides": {k: sorted(v) for k, v in
                          sorted(self.provides.items()) if v},
             "licence": t.expression, "licences": t.ids,
             "components": [c.id for c in t.components],
             "files": sorted(self.files),
             "size": size, "sha256": digest.hexdigest()}
        if self.source:
            m["source"] = {"pack": self.source}
        if self.built:
            m["built"] = list(self.built)
        if self.fidelity:
            m["fidelity"] = dict(sorted(self.fidelity.items()))
        if self.notes:
            m["notes"] = self.notes
        if self.title:
            m["title"] = self.title
        m.update(self.extra)
        return m


def _skipped(name: str) -> bool:
    return any(fnmatch.fnmatch(name, p) for p in SKIP)


def tree(path: Path, root: Path = ROOT) -> list[str]:
    """Files under @path that ship, as paths from @root."""
    out = []
    for p in sorted(path.rglob("*")):
        rel = p.relative_to(path)
        if p.is_file() and not any(_skipped(part) for part in rel.parts):
            out.append(p.relative_to(root).as_posix())
    return out


def release_version(root: Path = ROOT) -> str:
    pkg = root / "vscode" / "package.json"
    if pkg.is_file():
        return json.loads(pkg.read_text(encoding="utf-8"))["version"]
    return "0.0.0"


def _json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def click_models(qemu: Path, machine: str, slot: str) -> list[str]:
    """The Click models @qemu has: it lists them when @slot is given one
    it does not know."""
    proc = subprocess.run(
        [str(qemu), "-M", f"{machine},{slot}=pp-packs-probe", "-display",
         "none", "-monitor", "none", "-S"],
        env=qemu_env(), stdin=subprocess.DEVNULL, capture_output=True,
        text=True, errors="replace", timeout=30)
    m = re.search(r"\(known: ([^)]*)\)", proc.stderr)
    if not m:
        raise RuntimeError(f"{qemu.name} did not list its Click models: "
                           f"{proc.stderr.strip()[:200]}")
    return [n.strip() for n in m.group(1).split(",")
            if n.strip() and n.strip() != "none"]


def engine_info(target: str, boards: list[dict]) -> dict | None:
    """Machines and Click models of the QEMU build for @target, or None
    when there is none."""
    try:
        qemu = find_qemu(target=target)
    except QemuNotFound:
        return None
    info = {"qemu": str(qemu), "version": qemu_version(qemu),
            "machines": [m.name for m in list_machines(qemu)],
            "chips": list_chips(qemu, target), "clicks": []}
    for b in boards:
        slots = [h["slot"] for h in b.get("headers", []) if "slot" in h]
        if b.get("machine") and not kits.renode_only(b) and machine_target(b["machine"]) == target and slots:
            info["clicks"] = click_models(qemu, b["machine"], slots[0])
            break
    return info


def inventory(root: Path = ROOT, engines: dict[str, dict | None] | None = None
              ) -> list[Pack]:
    """The packs @root makes. @engines: engine_info() per target ("arm",
    "avr", "pic24"); missing or None leaves that engine's machines and Clicks out
    of its manifest."""
    web = root / "tools" / "pp_web"
    boards = [_json(p) for p in sorted((web / "boards").glob("*/board.json"))]
    clicks = _json(web / "clicks.json")
    templates = _json(web / "templates.json")
    engines = engines or {}

    core_dirs = [root / "tools" / d for d in ("pp", "pp_analog")]
    core = Pack("core", "core", files=["tools/__init__.py", "tools/store.py", "tools/model_registry.py", "tools/validate_pwm_rc_adc.py"],
                built=["python: the python.org embeddable Python with aiohttp "
                       "(scripts/build_vsix.py)"],
                notes="The engine, the page and the analog bench (ngspice is "
                      "the 'analog' pack). Templates and Clicks come with the "
                      "packs that provide them.")
    for d in core_dirs:
        core.files += tree(d, root)
    # The web PCB tools call the EDA core through this wrapper and fall
    # back to their own Python when its compiled module is not installed
    # (it is a build output, to become a pack of its own: docs/design/eda-core.md).
    core.files.append("tools/pp_eda/__init__.py")
    core.files += tree(root / "models", root)
    # Source-only evidence remains a missing fingerprint in a slim install;
    # configurations and validators travel, without copying the entire fleet.
    core.files += tree(root / "board_support", root)
    core.files += tree(root / "profiles", root)
    core.files += tree(root / "catalog", root)
    core.files += tree(root / "generator", root)
    core.files += tree(root / "overlays", root)
    core.files += ["firmware/hello/tests/pwm_rc_adc.c",
                   "firmware/hello/circuits/pwm_rc_adc.cir"]
    for p in tree(web, root):
        rel = p[len("tools/pp_web/"):]
        if not rel.startswith(("boards/", "clicks/")) and \
                rel not in ("clicks.json", "templates.json"):
            core.files.append(p)
    packs = [core]

    for target in TARGETS:
        info = engines.get(target)
        packs.append(Pack(
            f"qemu-{target}", "engine", requires={"core": CORE},
            provides={"machines": info["machines"] if info else [],
                      "chips": info["chips"] if info else [],
                      "clicks": info["clicks"] if info else []},
            built=[f"qemu/{exe_name(target).removesuffix('.exe')}.exe "
                   "and the MSYS2 DLLs it "
                   "links (stripped, scripts/build_vsix.py)"],
            source="qemu-src", title=f"QEMU for {target.upper()} boards",
            notes=f"Built from QEMU {QEMU_BASE} and qemu/patches/ "
                  f"({_patch_range(root)}); the source is the 'qemu-src' "
                  "pack" + (f"; {info['version']}" if info else "")))

    devices = sorted(p.stem for p in (root / "devices").glob("*.json"))
    for family in sorted(set(FAMILIES[d] for d in devices)):
        ours = [d for d in devices if FAMILIES[d] == family]
        packs.append(Pack(family, "family", requires={"core": CORE},
                          provides={"devices": ours}, title=f"{family} devices",
                          files=[f"devices/{d}.json" for d in ours]))

    for b in boards:
        renode = kits.renode_only(b)
        machine = b.get("machine")
        target = machine_target(machine) if machine and not renode else "arm"
        # A kit that is data runs on any engine with the generic machines
        # (0.7 on) and its chip; a compiled board needs its own machine
        kit = b.get("kit")
        # A kit pp-qemu has no model of runs on Renode alone: it needs the
        # Renode pack, and names no QEMU chip
        engine = "renode" if renode else f"qemu-{target}"
        # A template's Clicks come with its board: without them it would
        # set up with its sockets empty and say nothing
        ours = [t for t in templates if t["board"] == b["id"]]
        click_packs = {f"clicks-{clicks[c]['category']}": ENGINE for t in ours
                       for c in (t.get("clicks") or {}).values()}
        dev_key = b["device"].lower()
        fam_req = {FAMILIES[dev_key]: ENGINE} if dev_key in FAMILIES else {}
        pack = Pack(b["id"], "board",
                    requires={"core": CORE, **fam_req,
                              engine: ENGINE, **click_packs},
                    provides={"boards": [b["id"]],
                              "machines": [machine] if machine else [],
                              **({"chips": [f"{b['device']}-soc"]}
                                 if kit and not renode else {}),
                              "templates": [t["id"] for t in ours]},
                    files=tree(web / "boards" / b["id"], root),
                    fidelity={b["id"]: b["fidelity"]}, title=b["name"],
                    extra={"templates": ours})
        firmware = [b.get("demo_elf")] + [t.get("firmware") for t in ours]
        pack.files += sorted({f for f in firmware if f})
        packs.append(pack)

    for category in CLICK_CATEGORIES:
        ids = sorted(c for c, e in clicks.items() if e["category"] == category)
        packs.append(Pack(
            f"clicks-{category}", "clicks", requires={"core": CORE},
            provides={"clicks": ids}, title=f"{category.title()} Click boards",
            extra={"clicks": {c: clicks[c] for c in ids}},
            files=[f for c in ids for f in tree(web / "clicks" / c, root)],
            fidelity={c: clicks[c]["fidelity"] for c in ids},
            notes="Art and catalog only: each Click's model is in the engine "
                  "(any qemu-* pack whose 'clicks' lists it)."))

    packs += [
        Pack("debug", "tool", requires={"core": CORE},
             title="Firmware debugger (gdb)",
             built=["gdb: gdb-multiarch (Arm, AVR) with its Python and data "
                    "directory (scripts/build_vsix.py)"],
             source="debug-src",
             notes="Only for debugging firmware on the twin; the source of "
                   "gdb and its GPL and LGPL libraries is the 'debug-src' "
                   "pack."),
        Pack("assistant", "tool", requires={"core": CORE},
             title="AI assistant bridge (MCP)",
             files=tree(root / "tools" / "pp_mcp", root),
             built=["site-packages: mcp and what it pulls in (pywin32, "
                    "cryptography, pydantic: about 35 MB)"],
             notes="The MCP server an AI assistant drives the bench through."),
        Pack("bench", "tool", requires={"core": CORE},
             title="Test instruments (bench layer)",
             files=tree(root / "tools" / "bench", root)
             + tree(root / "tools" / "instruments", root),
             notes="Logic analyzers, scopes, supplies and the twin behind one "
                   "interface (docs/design/bench.md). Instrument APIs are "
                   "optional extras: PyVISA, logic2-automation, sigrok-cli "
                   "(requirements-bench.txt)."),
        Pack("renode", "engine", requires={"core": CORE},
             title="Renode, a second emulator",
             provides={"engines": ["renode"]},
             files=tree(root / "tools" / "pp_renode", root),
             built=["renode: the portable Renode build, unpacked, with its "
                    "licenses/ folder",
                    "renode-models: our C# models compiled by it, one DLL "
                    "(tools/pp_renode/assembly.py)"],
             notes="Boards with a Renode CPU and console run on it from the "
                   "side panel's Engine choice."),
        Pack("analog", "tool", requires={"core": CORE},
             notes="ngspice's shared library, installed separately (MSYS2 "
                   "mingw-w64-ucrt-x86_64-ngspice or $PP_NGSPICE): not "
                   "bundled, FFTW is GPL. The bench solves DC without it."),
        # The corresponding source of the GPL and LGPL binaries, published
        # beside them (GPLv2 3, LGPLv2.1 6(d), GPLv3 6(d)): never installed
        # unless asked for
        Pack("qemu-src", "source", title="Source of the QEMU packs",
             files=_patches(root) + ["qemu/setup.sh", "qemu/README.md"],
             built=[f"qemu-{QEMU_BASE[1:]}.tar.xz (upstream release) and "
                    "msys2/: the MSYS2 source packages of the LGPL libraries "
                    "the QEMU packs carry (scripts/build_vsix.py)"],
             notes=f"QEMU {QEMU_BASE}, the patch series every qemu-* pack of "
                   "this release was built from, and the build instructions "
                   "(BUILD.txt)."),
        Pack("debug-src", "source", title="Source of the debug pack",
             built=["msys2/: the MSYS2 source packages of gdb and its GPL "
                    "and LGPL libraries (scripts/build_vsix.py)"],
             notes="The corresponding source of the 'debug' pack."),
    ]
    return packs


def _patches(root: Path) -> list[str]:
    return sorted(p.relative_to(root).as_posix() for p in
                  (root / "qemu" / "patches").glob("[0-9][0-9][0-9][0-9]-*.patch"))


def _patch_range(root: Path) -> str:
    nums = sorted(int(p.name[:4]) for p in (root / "qemu" / "patches")
                  .glob("[0-9][0-9][0-9][0-9]-*.patch"))
    return f"{nums[0]:04d}-{nums[-1]:04d}" if nums else "none"


def manifests(qemu: bool = True, root: Path = ROOT) -> list[dict]:
    """pack.json for every pack; @qemu: ask the QEMU builds what they
    provide (else engine packs list no machines or Clicks)."""
    boards = [_json(p) for p in
              sorted((root / "tools" / "pp_web" / "boards").glob("*/board.json"))]
    engines = {t: engine_info(t, boards) for t in TARGETS} if qemu \
        else {}
    version = release_version(root)
    return [p.manifest(version, root) for p in inventory(root, engines)]


def _zip_add(z: zipfile.ZipFile, name: str, data: bytes) -> int:
    """Add @name so that the same content always makes the same zip."""
    info = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_STORED if name.endswith(STORED) \
        else zipfile.ZIP_DEFLATED
    info.external_attr = 0o644 << 16
    z.writestr(info, data)
    return len(data)


def _built_files(folder: Path) -> list[tuple[str, Path]]:
    return [(p.relative_to(folder).as_posix(), p)
            for p in sorted(folder.rglob("*")) if p.is_file() and
            p.name != STAMP and
            not any(_skipped(part) for part in p.relative_to(folder).parts)]


# -- What a binary was built from, and its source -----------------------------

def _patch_ids(text: bytes, cwd: Path | None = None) -> list[str]:
    """git patch-id --stable of each patch in @text (format-patch output),
    in order: the same for a patch file and for the commit it made."""
    r = subprocess.run(["git", "patch-id", "--stable"], input=text,
                       capture_output=True, cwd=cwd, check=True)
    return [line.split()[0] for line in r.stdout.decode().splitlines()
            if line.strip()]


def _series(ids: list[str]) -> dict:
    return {"base": QEMU_BASE, "patches": len(ids),
            "sha256": hashlib.sha256("\n".join(ids).encode()).hexdigest()}


def patch_series(root: Path = ROOT) -> dict:
    """The patch series in qemu/patches/: {"base", "patches", "sha256"},
    the sha256 over each patch's patch-id."""
    text = b"".join((root / p).read_bytes() for p in _patches(root))
    return _series(_patch_ids(text, root))


def qemu_built_from(binary: Path, src: Path, env: dict | None = None) -> dict:
    """What the QEMU @binary was built from, from its version string (git
    describe, written into it at build time) and the pp-qemu checkout @src:
    the series of commits over QEMU_BASE as patch-ids, as patch_series()
    has it for the patch files. A build from a dirty tree is refused: no
    patch series says what it holds."""
    out = subprocess.run([str(binary), "--version"], capture_output=True,
                         text=True, env=env, check=True).stdout
    m = re.search(r"\((v[\d.]+)-(\d+)-g([0-9a-f]+)(-dirty)?\)", out)
    if not m:
        raise PackError(f"{binary.name}: no git version in {out.strip()!r}")
    if m[4]:
        raise PackError(f"{binary.name} was built from a dirty tree "
                        f"({m[0]}): build it from committed sources")
    if m[1] != QEMU_BASE:
        raise PackError(f"{binary.name} is based on {m[1]}, not {QEMU_BASE}")
    commit = subprocess.run(["git", "-C", str(src), "rev-parse",
                             f"{m[3]}^{{commit}}"], capture_output=True,
                            text=True, check=True).stdout.strip()
    text = subprocess.run(["git", "-C", str(src), "format-patch", "--stdout",
                           f"{QEMU_BASE}..{commit}"], capture_output=True,
                          check=True).stdout
    stamp = {"describe": m[0].strip("()"), "commit": commit,
             "series": _series(_patch_ids(text, src))}
    status = binary.parent / "config.status"
    if status.is_file():
        exec_line = [x for x in status.read_text(errors="replace")
                     .splitlines() if x.startswith("exec ")]
        if exec_line:
            stamp["configure"] = exec_line[-1].removeprefix("exec ") \
                .replace(' "$@"', "")
    return stamp


class PackError(Exception):
    """A pack that must not be built as staged."""


def _source_packages(pack_id: str, root: Path) -> dict[str, str]:
    """MSYS2 package -> version whose source pack @pack_id carries."""
    out = {}
    for c in licences.load(root).components:
        if pack_id in c.source_in:
            for pkg in c.msys2:
                out[pkg] = c.version
    return dict(sorted(out.items()))


def source_stamp(pack: Pack, root: Path = ROOT) -> dict:
    """What source pack @pack holds, as its binary packs' stamps say it."""
    out: dict = {}
    if pack.id == "qemu-src":
        out["series"] = patch_series(root)
    pkgs = _source_packages(pack.id, root)
    if pkgs:
        out["packages"] = pkgs
    return out


def check_source(binary: dict, stamp: dict, source: dict | None,
                 root: Path = ROOT) -> list[str]:
    """Why binary pack @binary (its stamp @stamp) does not match its source
    pack's @source stamp, or []: its patch series and every MSYS2 package
    it carries, at the version the licence inventory names."""
    problems = []
    if source is None:
        return [f"{binary['id']}: its source pack {binary['source']['pack']} "
                "is not built"]
    if "series" in stamp and stamp["series"] != source.get("series"):
        problems.append(f"{binary['id']} was built from {stamp['series']}, "
                        f"its source pack holds {source.get('series')}")
    comps = {p: c for c in licences.load(root).components for p in c.msys2}
    for pkg, version in sorted(stamp.get("packages", {}).items()):
        c = comps.get(pkg)
        if c is None:
            problems.append(f"{binary['id']}: {pkg} is not in "
                            "licences/inventory.yaml")
        elif c.version != version:
            problems.append(f"{binary['id']}: {pkg} {version} staged, the "
                            f"licence inventory has {c.version}")
        elif binary["source"]["pack"] in c.source_in and \
                source.get("packages", {}).get(pkg) != version:
            problems.append(f"{binary['id']}: {pkg} {version}, its source "
                            f"pack has {source.get('packages', {}).get(pkg)}")
    return problems


def _build_text(pack: Pack, stamp: dict) -> str:
    series = stamp.get("series", {})
    return f"""{pack.title}
{"=" * len(pack.title)}

QEMU {QEMU_BASE} (qemu-{QEMU_BASE[1:]}.tar.xz, the upstream release) with the
{series.get("patches")} patches in qemu/patches/ (patch-id series sha256
{series.get("sha256")}), as every qemu-* pack of this release was built.
Each qemu-* pack's pack.json "source" names the same series, the commit it
was built at and its configure line.

To rebuild, in an MSYS2 UCRT64 shell (Windows), or on Linux or macOS:

  mkdir pp-qemu && tar -xJf qemu-{QEMU_BASE[1:]}.tar.xz -C pp-qemu \
      --strip-components=1
  cd pp-qemu && git init -q && git add -A && git commit -qm upstream
  git am --keep-cr --whitespace=nowarn ../qemu/patches/*.patch

or let qemu/setup.sh clone {QEMU_BASE} and apply the patches itself:

  qemu/setup.sh [--no-build] [QEMU_DIR]

setup.sh then configures and builds each target as the packs were built
(build/ for Arm, build-avr/, build-mips/, build-pic16/, build-pic18/ and
build-pic24/: --target-list=<target>-softmmu --without-default-features
--disable-docs --disable-werror, Arm with --enable-fdt=system), and the
packs carry the stripped binaries with the MSYS2 DLLs they link.

msys2/ holds the MSYS2 source packages (PKGBUILD, patches and upstream
tarball) of the GPL and LGPL libraries beside the binaries, at the versions
the binary packs carry; build them with makepkg-mingw.
"""


def build_pack(pack: Pack, out: Path, stage: Path | None, version: str,
               root: Path = ROOT) -> dict:
    """Write @pack's zip into @out; returns its index entry. @stage/<id>/
    holds what it has that is not in the repository. Refuses a file the
    licence inventory does not cover, and a binary pack with no record of
    what it was built from."""
    folder = stage / pack.id if pack.built and stage else None
    built = _built_files(folder) if folder else []
    staged = dict(built)

    def read(p: str) -> bytes:
        return staged[p].read_bytes() if p in staged else \
            (root / p).read_bytes()

    t = pack.terms(root, [rel for rel, _ in built], read)
    if t.unmatched:
        raise PackError(f"{pack.id}: no licence in licences/inventory.yaml "
                        f"for {', '.join(t.unmatched[:5])}")
    tag = store.platform_tag() if pack.built else "any"
    m = pack.manifest(version, root, t)
    m["platform"] = tag
    if pack.source:
        if not (folder and (folder / STAMP).is_file()):
            raise PackError(f"{pack.id}: no {STAMP} in the stage: what was "
                            "it built from?")
        m["source"].update(json.loads((folder / STAMP).read_text("utf-8")))
    if pack.kind == "source":
        m.update(source_stamp(pack, root))
    # Where its GPL and LGPL parts' source is: the source pack it names
    sources = {pack.source: f"pack '{pack.source}' {version}"}         if pack.source else {}
    extra = {licences.NOTICES: licences.notices(
        f"{pack.title or pack.id} ({pack.id} {version})", t, root,
        sources).encode()}
    offer = None if pack.kind == "source" else         licences.source_offer(f"{pack.id} {version}", t, root, sources)
    if offer:
        extra[licences.OFFER] = offer.encode()
    if pack.id == "qemu-src":
        extra["BUILD.txt"] = _build_text(pack, m).encode()
    extra.update(licences.notice_files(t, root))
    m["notices"] = sorted(extra)
    suffix = "" if tag == "any" else f"-{tag}"
    name = f"{pack.id}-{version}{suffix}.zip"
    size = 0
    with zipfile.ZipFile(out / name, "w") as z:
        size += _zip_add(z, "pack.json", json.dumps(m, indent=1).encode())
        for f in sorted(pack.files):
            size += _zip_add(z, f, (root / f).read_bytes())
        for rel, path in built:
            size += _zip_add(z, rel, path.read_bytes())
        for rel, data in sorted(extra.items()):
            size += _zip_add(z, rel, data)
    digest = hashlib.sha256()
    with open(out / name, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    entry = {k: m[k] for k in ("id", "kind", "version", "platform", "requires",
                               "provides", "licence", "licences")}
    entry.update(url=name, size=size, download=(out / name).stat().st_size,
                 sha256=digest.hexdigest())
    for k in ("title", "fidelity", "notes", "source", "series", "packages"):
        if k in m:
            entry[k] = m[k]
    return entry


def build(out: Path, stage: Path | None = None,
          only: list[str] | None = None, qemu: bool = True,
          root: Path = ROOT) -> dict:
    """Write the packs into @out with their index, packs.json. A pack whose
    build products are not in @stage is left out and listed in "skipped".
    Source packs come first; a binary pack whose source pack (built now, or
    already in @out) does not hold what it was built from is refused."""
    boards = [_json(p) for p in
              sorted((root / "tools" / "pp_web" / "boards").glob("*/board.json"))]
    engines = {t: engine_info(t, boards) for t in TARGETS} if qemu \
        else {}
    version = release_version(root)
    out.mkdir(parents=True, exist_ok=True)
    before = {}
    if (out / "packs.json").is_file():
        before = {e["id"]: e for e in
                  _json(out / "packs.json").get("packs", [])
                  if e.get("kind") == "source" and e["version"] == version}
    entries, skipped = [], []
    order = sorted(inventory(root, engines), key=lambda p: p.kind != "source")
    for pack in order:
        if pack.kind == "core" or (only and pack.id not in only) or \
                not (pack.files or pack.built):
            continue
        if pack.built and not (stage and (stage / pack.id).is_dir()):
            skipped.append(pack.id)
            continue
        if pack.source:
            have = {e["id"]: e for e in entries}
            source = have.get(pack.source) or before.get(pack.source)
            stamp_file = stage / pack.id / STAMP
            stamp = json.loads(stamp_file.read_text("utf-8")) \
                if stamp_file.is_file() else {}
            problems = check_source(
                {"id": pack.id, "source": {"pack": pack.source}}, stamp,
                source, root)
            if problems:
                raise PackError("refusing to build a binary pack whose "
                                "source pack does not match:\n  " +
                                "\n  ".join(problems))
        entries.append(build_pack(pack, out, stage, version, root))
    index = {"format": store.INDEX_FORMAT, "version": version,
             "packs": entries}
    (out / "packs.json").write_text(json.dumps(index, indent=1) + "\n",
                                    encoding="utf-8")
    return {**index, "skipped": skipped}


def write(manifests_: list[dict], out: Path) -> None:
    for m in manifests_:
        (out / m["id"]).mkdir(parents=True, exist_ok=True)
        (out / m["id"] / "pack.json").write_text(
            json.dumps(m, indent=1) + "\n", encoding="utf-8")
