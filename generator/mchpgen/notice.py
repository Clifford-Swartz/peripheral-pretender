# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The copyright and licence notice of a device pack file (ATDF or EDC),
carried into everything generated from it.

Microchip states its terms in three places: the pack's LICENSE.txt (and the
.pdsc's <license>, which names it), and some files' own header comment
(ATDFs: "Copyright (c) 2019 Microchip Technology Inc. SPDX-License-Identifier:
Apache-2.0"). The pack's statement comes first; a file's own SPDX line stands
in where the pack has none; where neither exists the notice says so, as the
licence inventory found for AVR-Ex_DFP 2.8.189 (AVR64EA48.atdf).
"""

from __future__ import annotations

import os
import re
import textwrap
import xml.etree.ElementTree as ET

NONE_FOUND = "NOASSERTION"
_COPYRIGHT = re.compile(r"Copyright\s*\([cC]\)\s*((?:19|20)\d\d(?:\s*[-,]\s*"
                        r"(?:19|20)\d\d)*)\s*,?\s*(Microchip Technology "
                        r"Inc\.?|Microchip Technology Incorporated)")
_SPDX = re.compile(r"SPDX-License-Identifier:\s*([\w.+-]+(?:\s+(?:AND|OR|WITH)"
                   r"\s+[\w.+-]+)*)")
_NBSP = " "


def pack_dir(path: str) -> str | None:
    """The folder of the device pack (its *.pdsc) that holds @path."""
    d = os.path.dirname(os.path.abspath(path))
    for _ in range(6):
        if _has_pdsc(d):
            return d
        d = os.path.dirname(d)
    return None


def _has_pdsc(d: str) -> bool:
    try:
        return any(f.endswith(".pdsc") for f in os.listdir(d))
    except OSError:
        return False


def _head(path: str, size: int = 8192) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read(size)
    except OSError:
        return ""


def _copyright(text: str) -> str:
    m = _COPYRIGHT.search(text)
    if not m:
        return ""
    return f"Copyright (c) {m[1]} Microchip Technology Inc."


def _licence_of(text: str) -> str:
    """SPDX id of a licence text we recognise, else ''."""
    if "Apache License, Version 2.0" in text:
        return "Apache-2.0"
    return ""


def dfp_notice(path: str) -> dict:
    """{"copyright", "licence" (SPDX, or NOASSERTION), "basis"} for the pack
    file @path: what the pack and the file say, and where it was found."""
    head = _head(path)
    file_copy, file_spdx = _copyright(head), _SPDX.search(head)
    pack = pack_dir(path)
    pack_licence, basis, pack_copy = "", "", ""
    if pack:
        lic = os.path.join(pack, "LICENSE.txt")
        if os.path.isfile(lic):
            text = _head(lic, 65536)
            pack_licence = _licence_of(text) or "LicenseRef-DFP-LICENSE.txt"
            pack_copy = _copyright(text)
            basis = "the pack's LICENSE.txt"
        else:
            for f in sorted(os.listdir(pack)):
                if not f.endswith(".pdsc"):
                    continue
                try:
                    root = ET.parse(os.path.join(pack, f)).getroot()
                except ET.ParseError:
                    continue
                el = root.find("license")
                if el is not None and (el.text or "").strip():
                    pack_licence = "LicenseRef-DFP-" + el.text.strip()
                    basis = "the pack's .pdsc <license>"
    if pack_licence:
        licence = pack_licence
    elif file_spdx:
        licence = file_spdx[1]
        basis = "the file's SPDX line; the pack has no LICENSE.txt"
    else:
        licence = NONE_FOUND
        basis = "no licence statement found in the file or its pack"
    return {"copyright": file_copy or pack_copy, "licence": licence,
            "basis": basis}


def notice_text(file: str, dfp: str, version: str, notice: dict) -> str:
    """One paragraph: where the data came from and on what terms. @file
    may name several files of one pack."""
    src = f"{file} ({dfp} {version})".replace(" )", ")")
    if notice["licence"] == NONE_FOUND:
        if notice["copyright"]:
            terms = (f"{notice['copyright']}; no licence statement found in "
                     "the file or its pack")
        else:
            terms = ("no copyright or licence statement found in the file "
                     "or its pack")
        return f"Data derived from {src}, Microchip Technology Inc.: {terms}."
    who = notice["copyright"] or \
        "Microchip Technology Inc. (no copyright line found)"
    return (f"Data derived from {src}: {who} Licensed under "
            f"{notice['licence']} ({notice['basis']}).")


def c_lines(sources: list[tuple[str, str, str, dict]],
            width: int = 80) -> list[str]:
    """Comment lines (" * ...") for @sources: (file, dfp, version, notice)
    each; the files of one pack with one notice share a paragraph."""
    groups: dict[tuple, list[str]] = {}
    for file, dfp, version, notice in sources:
        key = (dfp, version, notice["copyright"], notice["licence"],
               notice["basis"])
        if file not in groups.setdefault(key, []):
            groups[key].append(file)
    out: list[str] = []
    for (dfp, version, copy, licence, basis), files in groups.items():
        text = notice_text(", ".join(files), dfp, version,
                           {"copyright": copy, "licence": licence,
                            "basis": basis})
        # "Copyright (c) 2019" stays on one line
        text = re.sub(r"Copyright \(c\) (\d)",
                      lambda m: f"Copyright{_NBSP}(c){_NBSP}{m[1]}", text)
        out += [" * " + line.replace(_NBSP, " ") for line in
                textwrap.wrap(text, width - 3, break_on_hyphens=False,
                              break_long_words=False)]
    return out


def json_field(notice: dict) -> dict:
    return {"copyright": notice["copyright"], "licence": notice["licence"],
            "basis": notice["basis"]}
