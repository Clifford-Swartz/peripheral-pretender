# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Generate lightweight, zero-bloat board packages (board.json + top.svg) for
official Microchip dev tools and ecosystem Microchip-silicon boards.

All silicon descriptors are resolved on demand from ~/.mchp_packs/Microchip/
via tools/pp_renode/atdf_cache.py and edc_cache.py, keeping git repo overhead
under ~2.5 KB per board.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
BOARDS_DIR = ROOT / "tools" / "pp_web" / "boards"
VERIFIED_PATH = ROOT / "catalog" / "chips-renode-verified.json"
MANIFESTS = [
    ("microchip_official", ROOT / "scripts" / "boards_wave_microchip_official.json"),
    ("ecosystem", ROOT / "scripts" / "boards_wave_ecosystem.json"),
    ("microchip_official_2", ROOT / "scripts" / "boards_wave_microchip_official_2.json"),
    ("ecosystem_2", ROOT / "scripts" / "boards_wave_ecosystem_2.json"),
]

PALETTE = {
    "arm_m0p": ("#1b4332", "#40916c"),
    "arm_m4": ("#16324f", "#3e92cc"),
    "arm_m7": ("#2b193d", "#8338ec"),
    "arm_m23": ("#143d3d", "#2ec4b6"),
    "arm_m33": ("#1a2b4c", "#4cc9f0"),
    "mpu": ("#1f242d", "#58a6ff"),
    "mips": ("#3d1308", "#f77f00"),
    "avr8": ("#2d1b4e", "#a855f7"),
    "avr8x": ("#1b2e4b", "#38bdf8"),
    "xmega": ("#3b1d36", "#ec4899"),
    "pic16": ("#3d2817", "#f59e0b"),
    "pic18": ("#422006", "#fb923c"),
    "pic24": ("#1e3a2f", "#34d399"),
    "dspic33": ("#0f3443", "#22d3ee"),
    "dspic30": ("#1f3a40", "#67e8f9"),
}

FORM_DIMS = {
    "cnano": (72.0, 26.0),
    "xnano": (56.0, 26.0),
    "xmini": (70.0, 53.0),
    "xpro": (100.0, 60.0),
    "xult": (115.0, 90.0),
    "pim": (38.0, 38.0),
    "dim": (67.6, 30.0),
    "arduino_uno": (68.6, 53.4),
    "arduino_mega": (101.6, 53.3),
    "arduino_nano": (45.0, 18.0),
    "feather": (51.0, 23.0),
    "curiosity": (85.0, 55.0),
    "starter_kit": (90.0, 65.0),
    "evb": (105.0, 75.0),
}


def _esc(s: str) -> str:
    return (
        s.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def make_svg(entry: dict[str, Any]) -> str:
    bg, acc = PALETTE.get(entry.get("category", ""), ("#1c2541", "#5bc0be"))
    title = _esc(entry.get("part") or entry["id"].upper())
    subtitle = _esc(entry["name"][:48])
    dev = _esc(entry["device"].upper())
    ff = _esc(entry.get("form_factor", "evb").upper())
    vendor = _esc(entry.get("vendor", "MICROCHIP").upper())
    vcom = _esc(entry.get("vcom") or "UART / DEBUG")
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 480" width="800" height="480">
  <rect x="16" y="16" width="768" height="448" rx="18" fill="{bg}" stroke="{acc}" stroke-width="4"/>
  <rect x="275" y="146" width="250" height="184" rx="10" fill="#11161f" stroke="#7d8590" stroke-width="2"/>
  <circle cx="300" cy="172" r="7" fill="{acc}"/>
  <text x="400" y="230" fill="#e6edf3" font-family="monospace" font-size="17" font-weight="bold" text-anchor="middle">{dev}</text>
  <text x="400" y="256" fill="#8b949e" font-family="monospace" font-size="12" text-anchor="middle">{vendor} · {ff} · RENODE 1.17</text>
  <text x="48" y="64" fill="#f0f6fc" font-family="sans-serif" font-size="22" font-weight="bold">{title}</text>
  <text x="48" y="92" fill="#c9d1d9" font-family="sans-serif" font-size="14">{subtitle}</text>
  <circle cx="712" cy="96" r="10" fill="#f59e0b" stroke="#fde68a" stroke-width="2"/>
  <text x="712" y="124" fill="#fde68a" font-family="monospace" font-size="11" text-anchor="middle">LED0</text>
  <rect x="688" y="346" width="48" height="48" rx="8" fill="#21262d" stroke="#8b949e" stroke-width="2"/>
  <circle cx="712" cy="370" r="12" fill="#6e7681"/>
  <text x="712" y="414" fill="#c9d1d9" font-family="monospace" font-size="11" text-anchor="middle">SW0</text>
  <rect x="48" y="388" width="300" height="36" rx="6" fill="#0d1117" stroke="{acc}" stroke-width="1.5"/>
  <text x="198" y="411" fill="{acc}" font-family="monospace" font-size="12" text-anchor="middle">{vcom}</text>
</svg>
"""


def main() -> int:
    verified_data = json.loads(VERIFIED_PATH.read_text(encoding="utf-8"))
    verified_ok = {c["device"].lower() for c in verified_data["chips"] if c["status"] == "pass"}
    existing = {p.parent.name.lower() for p in BOARDS_DIR.glob("*/board.json")}

    seen_new: set[str] = set()
    created = 0
    skipped = 0

    for origin_tag, mpath in MANIFESTS:
        rows = json.loads(mpath.read_text(encoding="utf-8"))
        for entry in rows:
            bid = entry["id"].strip().lower()
            dev = entry["device"].strip().lower()
            if bid in seen_new:
                raise SystemExit(f"Duplicate id across manifests: {bid}")
            if dev not in verified_ok:
                raise SystemExit(f"Board {bid} references unverified device {dev!r}")
            seen_new.add(bid)

            bdir = BOARDS_DIR / bid
            if bid in existing and (bdir / "board.json").is_file():
                skipped += 1
                continue

            w, h = FORM_DIMS.get(entry.get("form_factor", "evb"), (90.0, 60.0))
            board_json: dict[str, Any] = {
                "id": bid,
                "name": entry["name"],
                "part": entry.get("part", bid.upper()),
                "device": dev,
                "category": entry.get("category", ""),
                "form_factor": entry.get("form_factor", "evb"),
                "vendor": entry.get("vendor", "Microchip"),
                "engine": "renode",
                "fidelity": {
                    "level": "atdf",
                    "checked": "On-demand ATDF/EDC descriptor verified live in MIT Renode 1.17.",
                },
                "vcom": entry.get("vcom", ""),
                "source": entry.get("source", origin_tag),
                "image": "top.svg",
                "px_per_mm": 10,
                "origin_mm": [0.0, h],
                "size_mm": [w, h],
                "leds": [],
                "buttons": [],
                "headers": [],
            }
            if entry.get("crystals"):
                board_json["crystals"] = entry["crystals"]
            if entry.get("url"):
                board_json["url"] = entry["url"]

            bdir.mkdir(parents=True, exist_ok=True)
            (bdir / "board.json").write_text(json.dumps(board_json, indent=2) + "\n", encoding="utf-8")
            (bdir / "top.svg").write_text(make_svg(entry), encoding="utf-8")
            created += 1

    total = len(list(BOARDS_DIR.glob("*/board.json")))
    print(f"Created {created} new board packages (skipped {skipped} existing) -> {total} total boards in {BOARDS_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
