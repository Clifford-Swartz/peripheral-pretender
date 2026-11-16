# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Licences of what ships, from licences/inventory.yaml.

Each pack's licence label, its THIRD-PARTY-NOTICES.txt and the licence texts
it carries (LICENSES/) come from the inventory, not from strings typed into
the pack list: a component says which files of which packs it is, and a file
no component covers stops the build (packs.build_pack) and the tests
(tests/test_licences.py).

    terms(pack_id, kind, paths, read)   the components a pack's files are,
                                        its licence expression and ids
    notice_files(terms)                 LICENSES/<path> -> bytes to carry
    notices(title, terms)               THIRD-PARTY-NOTICES.txt
    source_offer(...)                   SOURCE-OFFER.txt for copyleft parts
"""

from __future__ import annotations

import functools
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parents[2]
INVENTORY = Path("licences") / "inventory.yaml"
TEXTS = Path("licences") / "texts"
NOASSERTION = "LicenseRef-Microchip-NoLicenceFound"
NOTICES = "THIRD-PARTY-NOTICES.txt"
OFFER = "SOURCE-OFFER.txt"
COPYLEFT = re.compile(r"\b(?:L?GPL|MPL|CC-BY-SA)-")

# Trove classifiers of the wheels we ship, as SPDX
_TROVE = {
    "MIT License": "MIT", "Apache Software License": "Apache-2.0",
    "BSD License": "BSD-3-Clause", "ISC License (ISCL)": "ISC",
    "Python Software Foundation License": "PSF-2.0",
    "Mozilla Public License 2.0 (MPL 2.0)": "MPL-2.0",
}
_LICENSE_WORDS = {
    "MIT": "MIT", "MIT License": "MIT", "Apache 2.0": "Apache-2.0",
    "Apache-2.0": "Apache-2.0", "Apache License 2.0": "Apache-2.0",
    "Apache Software License": "Apache-2.0", "BSD": "BSD-3-Clause",
    "BSD-3-Clause": "BSD-3-Clause", "PSF": "PSF-2.0", "PSF-2.0": "PSF-2.0",
    "ISC": "ISC", "MIT-0": "MIT-0",
}


@dataclass
class Component:
    id: str
    name: str
    version: str
    licence: str = ""
    licence_from: str = ""
    copyright: str = ""
    url: str = ""
    source: str = ""
    source_in: list[str] = field(default_factory=list)
    msys2: list[str] = field(default_factory=list)
    notices: list[str] = field(default_factory=list)
    ships: list[dict] = field(default_factory=list)
    note: str = ""

    def covers(self, pack_id: str, kind: str, path: str) -> bool:
        for s in self.ships:
            if "pack" in s and not _match(pack_id, s["pack"]):
                continue
            if "kind" in s and s["kind"] != kind:
                continue
            if any(_match(path, g) for g in s["files"]) and \
                    not any(_match(path, g) for g in s.get("exclude", [])):
                return True
        return False

    def named_for(self, pack_id: str, kind: str) -> bool:
        """Its ships name @pack_id itself (not only its kind)."""
        return any("pack" in s and _match(pack_id, s["pack"]) and
                   s.get("kind", kind) == kind for s in self.ships)


@dataclass
class Inventory:
    owner: dict
    refs: dict[str, str]
    components: list[Component]

    def component(self, cid: str) -> Component:
        return next(c for c in self.components if c.id == cid)

    def covering(self, pack_id: str, kind: str, path: str) -> list[Component]:
        return [c for c in self.components if c.covers(pack_id, kind, path)]


@dataclass
class Terms:
    """What one artefact holds, licence-wise."""
    pack: str
    components: list[Component]
    expressions: dict[str, list[str]]   # component id -> its licence(s) here
    unmatched: list[str]
    details: dict[str, list[str]]       # component id -> per-file lines

    @property
    def expression(self) -> str:
        seen: list[str] = []
        for c in self.components:
            for e in self.expressions[c.id]:
                # "A AND B" adds A and B, each once
                simple = "(" not in e and " OR " not in e
                parts = e.split(" AND ") if simple else [e]
                seen += [p for p in parts if p not in seen]
        return " AND ".join(f"({e})" if " OR " in e and len(seen) > 1
                            else e for e in seen)

    @property
    def ids(self) -> list[str]:
        return licence_ids(self.expression)


def _glob_re(pattern: str) -> re.Pattern:
    out, i = "", 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out += "(?:.*/)?"           # any folders, or none
            i += 3
        elif pattern.startswith("**", i):
            out += ".*"
            i += 2
        elif pattern[i] == "*":
            out += "[^/]*"
            i += 1
        elif pattern[i] == "?":
            out += "[^/]"
            i += 1
        else:
            out += re.escape(pattern[i])
            i += 1
    return re.compile(out + r"\Z")


@functools.lru_cache(maxsize=None)
def _compiled(pattern: str) -> re.Pattern:
    return _glob_re(pattern)


def _match(path: str, pattern: str) -> bool:
    return bool(_compiled(pattern).match(path))


def _list(value) -> list[str]:
    if value is None:
        return []
    return [value] if isinstance(value, str) else list(value)


@functools.lru_cache(maxsize=4)
def _load(path: str, mtime: float) -> Inventory:
    import yaml                 # build-time only: not needed to run packs
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    comps = []
    for c in data["components"]:
        comps.append(Component(
            id=c["id"], name=c["name"], version=str(c.get("version", "")),
            licence=c.get("licence", ""),
            licence_from=c.get("licence_from", ""),
            copyright=c.get("copyright", ""), url=c.get("url", ""),
            source=c.get("source", ""), source_in=_list(c.get("source_in")),
            msys2=_list(c.get("msys2")), notices=_list(c.get("notices")),
            ships=c.get("ships", []), note=" ".join(str(c.get("note", ""))
                                                    .split())))
    return Inventory(owner=data["owner"], refs=data.get("refs", {}),
                     components=comps)


def load(root: Path = ROOT) -> Inventory:
    path = root / INVENTORY
    return _load(str(path), path.stat().st_mtime)


def licence_ids(expression: str) -> list[str]:
    """The licences an SPDX expression names, "X WITH Y" kept whole."""
    tokens = [t for t in re.split(r"[()\s]+", expression) if t]
    out: list[str] = []
    i = 0
    while i < len(tokens):
        t = tokens[i]
        if t in ("AND", "OR"):
            i += 1
            continue
        if i + 2 < len(tokens) and tokens[i + 1] == "WITH":
            t = f"{t} WITH {tokens[i + 2]}"
            i += 3
        else:
            i += 1
        if t not in out:
            out.append(t)
    return sorted(out)


# -- Licences read from the files themselves ----------------------------------

def _device_licence(doc: dict) -> str:
    notice = (doc.get("source") or {}).get("notice")
    if not notice:
        return ""
    return NOASSERTION if notice["licence"] == "NOASSERTION" \
        else notice["licence"]


def _device_line(path: str, doc: dict) -> str:
    src = doc.get("source") or {}
    n = src.get("notice") or {}
    file = src.get("atdf") or src.get("edc") or src.get("file", "")
    pack = f"{src.get('dfp') or src.get('pack', '')} " \
        f"{src.get('dfp_version') or src.get('version', '')}".strip()
    if n.get("licence") == "NOASSERTION":
        terms = "no licence statement found in the file or its pack"
    else:
        terms = f"{n.get('copyright') or 'Microchip Technology Inc.'}, " \
            f"{n.get('licence')} ({n.get('basis')})"
    return f"{path}: from {file} ({pack}): {terms}"


def _wheel_licence(metadata: str) -> str:
    head = metadata.split("\n\n", 1)[0]
    m = re.search(r"^License-Expression:\s*(.+)$", head, re.M)
    if m:
        return m[1].strip()
    trove = [_TROVE[t] for t in re.findall(
        r"^Classifier:\s*License :: OSI Approved :: (.+?)\s*$", head, re.M)
        if t in _TROVE]
    if trove:
        return " OR ".join(dict.fromkeys(trove))
    m = re.search(r"^License:\s*(.+)$", head, re.M)
    value = m[1].strip() if m else ""
    if value in _LICENSE_WORDS:
        return _LICENSE_WORDS[value]
    # A License: field that is itself an SPDX expression
    if re.fullmatch(r"[A-Za-z0-9.+]+-[A-Za-z0-9.+-]*"
                    r"( (AND|OR) [A-Za-z0-9.+-]+)*", value):
        return value
    return ""


def terms(pack_id: str, kind: str, paths: list[str],
          read: Callable[[str], bytes] | None = None,
          root: Path = ROOT, declared: bool = False) -> Terms:
    """The components @paths (files of pack @pack_id, of @kind) are, and
    the licences they bring. @read(path): the bytes of one of @paths, for
    the components whose licence is in the files; @declared: also count
    the components the inventory names for this pack (a pack whose build
    products are not at hand)."""
    inv = load(root)
    found: dict[str, Component] = {}
    expr: dict[str, list[str]] = {}
    details: dict[str, list[str]] = {}
    unmatched = []
    for path in paths:
        comps = [c for c in inv.components if c.covers(pack_id, kind, path)]
        if not comps:
            unmatched.append(path)
            continue
        for c in comps:
            found.setdefault(c.id, c)
            lst = expr.setdefault(c.id, [])
            if c.licence_from == "device-notice":
                docs = _device_docs(path, read, root)
                for p, doc in docs:
                    lic = _device_licence(doc)
                    if not lic:
                        unmatched.append(f"{path} (no source.notice)")
                        continue
                    if lic not in lst:
                        lst.append(lic)
                    details.setdefault(c.id, []).append(_device_line(p, doc))
            elif c.licence_from == "dist-info":
                if path.endswith(".dist-info/METADATA") and read:
                    lic = _wheel_licence(read(path).decode("utf-8", "replace"))
                    dist = path.rsplit("/", 2)[-2].removesuffix(".dist-info")
                    if not lic:
                        unmatched.append(f"{path} (no licence in METADATA)")
                        continue
                    if lic not in lst:
                        lst.append(lic)
                    details.setdefault(c.id, []).append(f"{dist}: {lic}")
            elif c.licence not in lst:
                lst.append(c.licence)
    if declared:
        for c in inv.components:
            if c.id not in found and c.licence and \
                    c.named_for(pack_id, kind):
                found[c.id] = c
                expr[c.id] = [c.licence]
    order = [c for c in inv.components if c.id in found and expr.get(c.id)]
    return Terms(pack_id, order, {c.id: expr[c.id] for c in order},
                 unmatched, details)


def _device_docs(path: str, read, root: Path) -> list[tuple[str, dict]]:
    """devices/*.json: the file itself; chips/catalog.json: the device
    file of each entry."""
    raw = read(path) if read else (root / path).read_bytes()
    doc = json.loads(raw.decode("utf-8"))
    if isinstance(doc, list):           # the chip catalog
        out = []
        for entry in doc:
            dev = root / "devices" / f"{entry['device']}.json"
            out.append((f"{path} [{entry['device']}]",
                        json.loads(dev.read_text(encoding="utf-8"))))
        return out
    return [(path, doc)]


def merge(name: str, parts: list[Terms], root: Path = ROOT) -> Terms:
    """One Terms for an artefact made of @parts (the VSIX)."""
    expr: dict[str, list[str]] = {}
    details: dict[str, list[str]] = {}
    unmatched: list[str] = []
    for t in parts:
        for cid, es in t.expressions.items():
            lst = expr.setdefault(cid, [])
            lst += [e for e in es if e not in lst]
        for cid, ds in t.details.items():
            lst = details.setdefault(cid, [])
            lst += [d for d in ds if d not in lst]
        unmatched += [f"{t.pack}: {u}" for u in t.unmatched]
    order = [c for c in load(root).components if c.id in expr]
    return Terms(name, order, {c.id: expr[c.id] for c in order}, unmatched,
                 details)


# -- What an artefact carries -------------------------------------------------

def notice_files(t: Terms, root: Path = ROOT) -> dict[str, bytes]:
    """LICENSES/<path> -> bytes: the licence texts @t's components ask for
    (those in the pack itself stay where they are)."""
    # The owner's licence: every notice file starts from it
    out = {"LICENSES/LICENSE": (root / "LICENSE").read_bytes()}
    for c in t.components:
        for n in c.notices:
            if n == "LICENSE":
                out["LICENSES/LICENSE"] = (root / "LICENSE").read_bytes()
            elif n.startswith("texts/"):
                out[f"LICENSES/{n[len('texts/'):]}"] = \
                    (root / TEXTS / n[len("texts/"):]).read_bytes()
    return dict(sorted(out.items()))


def _where(n: str) -> str:
    if n == "LICENSE":
        return "LICENSES/LICENSE"
    if n.startswith("texts/"):
        return "LICENSES/" + n[len("texts/"):]
    if n.startswith("pack:"):
        rest = n[len("pack:"):]
        return f"{rest} (in this artefact)" if not rest.endswith("/") else \
            f"the licence files under {rest} (in this artefact)"
    return n


def notices(title: str, t: Terms, root: Path = ROOT,
            sources: dict[str, str] | None = None) -> str:
    """THIRD-PARTY-NOTICES.txt for an artefact with @t; @sources: pack id
    -> how to get it, for the components whose source a pack carries."""
    inv = load(root)
    o = inv.owner
    lines = [f"{title}: licences and notices", "=" * 72, "",
             f"{o['name']}. {o['copyright']}. {o['licence']} License "
             "(LICENSES/LICENSE).",
             "This artefact also holds the components below, each under its "
             "own terms.", "",
             f"Licences in this artefact: {', '.join(t.ids) or 'none'}", ""]
    for c in t.components:
        lines += [f"-- {c.name} ({c.version})", ""]
        lines.append(f"   Licence:   {' AND '.join(t.expressions[c.id])}")
        if c.copyright:
            lines.append(f"   Copyright: {c.copyright}")
        if c.url:
            lines.append(f"   Project:   {c.url}")
        if c.source:
            lines.append(f"   Source:    {c.source}")
        for s in c.source_in:
            if sources and s in sources:
                lines.append(f"   Corresponding source: {sources[s]}")
        for n in c.notices:
            lines.append(f"   Notice:    {_where(n)}")
        for d in t.details.get(c.id, []):
            lines.append(f"   - {d}")
        if c.note:
            lines += ["", *("   " + line for line in _wrap(c.note, 69))]
        lines.append("")
    refs = sorted({r for r in t.ids if r.startswith("LicenseRef-")})
    if refs:
        lines += ["-- Licence references", ""]
        for r in refs:
            text = inv.refs.get(r) or inv.refs.get(r.split(" WITH ")[0], "")
            lines += [f"   {r}:", *("     " + x for x in _wrap(text, 67)), ""]
    return "\n".join(lines).rstrip() + "\n"


def _wrap(text: str, width: int) -> list[str]:
    import textwrap
    return textwrap.wrap(" ".join(text.split()), width,
                         break_on_hyphens=False,
                         break_long_words=False) or [""]


def copyleft(t: Terms) -> list[Component]:
    """The components of @t whose terms ask for their source."""
    return [c for c in t.components
            if any(COPYLEFT.match(e) or " GPL" in e or "LGPL" in e
                   for e in t.expressions[c.id]) and c.source]


def source_offer(title: str, t: Terms, root: Path = ROOT,
                 sources: dict[str, str] | None = None) -> str | None:
    """SOURCE-OFFER.txt: where the corresponding source of @t's GPL and
    LGPL parts is, and the written offer that backs it; None when @t has
    none."""
    parts = copyleft(t)
    if not parts:
        return None
    o = load(root).owner
    lines = [f"{title}: corresponding source", "=" * 72, "",
             "This artefact contains programs and libraries licensed under "
             "the GNU GPL or LGPL:", ""]
    for c in parts:
        lic = " AND ".join(t.expressions[c.id])
        lines.append(f" - {c.name} {c.version} ({lic})")
        lines.append(f"     upstream source: {c.source}")
        for s in c.source_in:
            if sources and s in sources:
                lines.append(f"     corresponding source: {sources[s]}")
    packs = sorted({p for c in parts for p in c.source_in
                    if sources and p in sources})
    lines.append("")
    if packs:
        lines += _wrap("Their complete corresponding source is published as "
                       "source packs in the same pack index and release as "
                       "this artefact, under the same terms: "
                       + "; ".join(f"'{p}' ({sources[p]})" for p in packs)
                       + ". Install one with: py -m tools.pp packs install "
                       + packs[0], 72)
    if [c for c in parts if not set(c.source_in) & set(packs)]:
        lines += [""] + _wrap("The parts with no source pack named above are "
                              "unmodified upstream builds; their source is at "
                              "the upstream address given, and the written "
                              "offer below covers them too.", 72)
    lines += ["",
              *_wrap("Written offer: for at least three years from the date "
                     "you received this artefact, and for as long as spare "
                     "parts or support for it are offered, "
                     f"{o['copyright'].removeprefix('Copyright (c) 2026 ')} "
                     "will give any third party who asks a complete "
                     "machine-readable copy of the corresponding source of "
                     "the components above, on a medium customarily used for "
                     "software interchange, for no more than the cost of "
                     "physically performing the transfer. Ask at "
                     f"{o['contact']} or through {o['repository']}.", 72),
              "",
              *_wrap("Each binary pack's pack.json records what it was built "
                     "from (\"source\": the QEMU patch series hash and the "
                     "MSYS2 package versions); its source pack's pack.json "
                     "records the same, and the build refuses a binary pack "
                     "whose source pack does not match.", 72)]
    return "\n".join(lines) + "\n"
