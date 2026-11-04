# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Packs: the engine, the boards, the Clicks and the tools as units that
install on their own (docs/design/packs.md).

``inventory()`` lists the packs a checkout makes and what each holds:
repository files (paths from the root, as the engine resolves them) and
build products that are staged elsewhere (Python, QEMU, gdb). Engine packs
ask their QEMU binary which machines and Click models it has. Nothing
reads packs yet; this only describes today's content in pack terms.

    py -m tools.pp packs [--json] [--write DIR] [--no-qemu]
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from .qemu import QemuNotFound, find_qemu, list_chips, list_machines, \
    machine_target, \
    qemu_env, qemu_version

ROOT = Path(__file__).resolve().parents[2]
WEB = ROOT / "tools" / "pp_web"

KINDS = ("core", "engine", "family", "board", "clicks", "tool")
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
    "avr64ea48": "avr-ea",
    "atsame51j20a": "same5x",
}
# Not needed at run time (build_vsix.py leaves them out too): art and
# catalog tools, notes
SKIP = ("__pycache__", "*.pyc", "make_art.py", "render_click.py",
        "dxf_pads.py", "compose_carrier.py", "recolor_board.py", "gerber_art.py", "*.md")
GPL = "GPL-2.0-or-later"


@dataclass
class Pack:
    id: str
    kind: str
    requires: dict[str, str] = field(default_factory=dict)
    provides: dict[str, list[str]] = field(default_factory=dict)
    files: list[str] = field(default_factory=list)    # from the root
    built: list[str] = field(default_factory=list)    # staged by a build
    fidelity: dict[str, dict[str, str]] = field(default_factory=dict)
    licence: str = "MIT"
    notes: str = ""

    def manifest(self, version: str, root: Path = ROOT) -> dict:
        """pack.json: what the pack is, needs and holds; sha256 and size
        over its repository files (build products are hashed when they
        are staged)."""
        digest, size = hashlib.sha256(), 0
        for f in sorted(self.files):
            data = (root / f).read_bytes()
            digest.update(f.encode() + b"\0" + data)
            size += len(data)
        m = {"id": self.id, "kind": self.kind, "version": version,
             "requires": dict(sorted(self.requires.items())),
             "provides": {k: sorted(v) for k, v in
                          sorted(self.provides.items()) if v},
             "licence": self.licence, "files": sorted(self.files),
             "size": size, "sha256": digest.hexdigest()}
        if self.built:
            m["built"] = list(self.built)
        if self.fidelity:
            m["fidelity"] = dict(sorted(self.fidelity.items()))
        if self.notes:
            m["notes"] = self.notes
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
        if machine_target(b["machine"]) == target and slots:
            info["clicks"] = click_models(qemu, b["machine"], slots[0])
            break
    return info


def inventory(root: Path = ROOT, engines: dict[str, dict | None] | None = None
              ) -> list[Pack]:
    """The packs @root makes. @engines: engine_info() per target ("arm",
    "avr"); missing or None leaves that engine's machines and Clicks out
    of its manifest."""
    web = root / "tools" / "pp_web"
    boards = [_json(p) for p in sorted((web / "boards").glob("*/board.json"))]
    clicks = _json(web / "clicks.json")
    templates = _json(web / "templates.json")
    engines = engines or {}

    core_dirs = [root / "tools" / d for d in ("pp", "pp_analog")]
    core = Pack("core", "core", files=["tools/__init__.py"], built=[
        "python: the python.org embeddable Python with aiohttp "
        "(scripts/build_vsix.py)"],
        provides={"templates": [t["id"] for t in templates]},
        notes="The engine, the page, the analog bench (ngspice is the "
              "'analog' pack) and the catalogs; templates.json, clicks.json "
              "and adapters.json move into the packs that provide them "
              "when the engine reads packs.")
    for d in core_dirs:
        core.files += tree(d, root)
    for p in tree(web, root):
        rel = p[len("tools/pp_web/"):]
        if not rel.startswith(("boards/", "clicks/")) or \
                (rel.startswith("clicks/") and "/" not in rel[len("clicks/"):]):
            core.files.append(p)
    packs = [core]

    for target in ("arm", "avr"):
        info = engines.get(target)
        packs.append(Pack(
            f"qemu-{target}", "engine", requires={"core": ">=0.6"},
            provides={"machines": info["machines"] if info else [],
                      "chips": info["chips"] if info else [],
                      "clicks": info["clicks"] if info else []},
            built=[f"qemu/qemu-system-{target}.exe and the MSYS2 DLLs it "
                   "links (stripped, scripts/build_vsix.py)"],
            licence=GPL,
            notes=f"Built from QEMU v11.1.2 and qemu/patches/ "
                  f"({_patch_range(root)})" +
                  (f"; {info['version']}" if info else "")))

    devices = sorted(p.stem for p in (root / "devices").glob("*.json"))
    for family in sorted(set(FAMILIES[d] for d in devices)):
        ours = [d for d in devices if FAMILIES[d] == family]
        packs.append(Pack(family, "family", requires={"core": ">=0.6"},
                          provides={"devices": ours},
                          files=[f"devices/{d}.json" for d in ours]))

    for b in boards:
        target = machine_target(b["machine"])
        # A kit that is data runs on any engine with the generic machines
        # (0.7 on) and its chip; a compiled board needs its own machine
        kit = b.get("kit")
        pack = Pack(b["id"], "board",
                    requires={"core": ">=0.6", FAMILIES[b["device"]]: ">=0.6",
                              f"qemu-{target}": ">=0.7" if kit else ">=0.6"},
                    provides={"boards": [b["id"]], "machines": [b["machine"]],
                              **({"chips": [f"{b['device']}-soc"]} if kit else {}),
                              "templates": [t["id"] for t in templates
                                            if t["board"] == b["id"]]},
                    files=tree(web / "boards" / b["id"], root),
                    fidelity={b["id"]: b["fidelity"]})
        firmware = [b.get("demo_elf")] + [t.get("firmware") for t in templates
                                          if t["board"] == b["id"]]
        pack.files += sorted({f for f in firmware if f})
        packs.append(pack)

    for category in CLICK_CATEGORIES:
        ids = sorted(c for c, e in clicks.items() if e["category"] == category)
        packs.append(Pack(
            f"clicks-{category}", "clicks", requires={"core": ">=0.6"},
            provides={"clicks": ids},
            files=[f for c in ids for f in tree(web / "clicks" / c, root)],
            fidelity={c: clicks[c]["fidelity"] for c in ids},
            notes="Art and catalog only: each Click's model is in the engine "
                  "(any qemu-* pack whose 'clicks' lists it)."))

    packs += [
        Pack("debug", "tool", requires={"core": ">=0.6"},
             built=["gdb: gdb-multiarch (Arm, AVR) with its Python and data "
                    "directory (scripts/build_vsix.py)"],
             licence="GPL-3.0-or-later",
             notes="Only for debugging firmware on the twin."),
        Pack("assistant", "tool", requires={"core": ">=0.6"},
             files=tree(root / "tools" / "pp_mcp", root),
             built=["python wheels: mcp and what it pulls in (pywin32, "
                    "cryptography, pydantic: about 35 MB)"],
             notes="The MCP server an AI assistant drives the bench through."),
        Pack("analog", "tool", requires={"core": ">=0.6"},
             notes="ngspice's shared library, installed separately (MSYS2 "
                   "mingw-w64-ucrt-x86_64-ngspice or $PP_NGSPICE): not "
                   "bundled, FFTW is GPL. The bench solves DC without it."),
    ]
    return packs


def _patch_range(root: Path) -> str:
    nums = sorted(int(p.name[:4]) for p in (root / "qemu" / "patches")
                  .glob("[0-9][0-9][0-9][0-9]-*.patch"))
    return f"{nums[0]:04d}-{nums[-1]:04d}" if nums else "none"


def manifests(qemu: bool = True, root: Path = ROOT) -> list[dict]:
    """pack.json for every pack; @qemu: ask the QEMU builds what they
    provide (else engine packs list no machines or Clicks)."""
    boards = [_json(p) for p in
              sorted((root / "tools" / "pp_web" / "boards").glob("*/board.json"))]
    engines = {t: engine_info(t, boards) for t in ("arm", "avr")} if qemu \
        else {}
    version = release_version(root)
    return [p.manifest(version, root) for p in inventory(root, engines)]


def write(manifests_: list[dict], out: Path) -> None:
    for m in manifests_:
        (out / m["id"]).mkdir(parents=True, exist_ok=True)
        (out / m["id"] / "pack.json").write_text(
            json.dumps(m, indent=1) + "\n", encoding="utf-8")
