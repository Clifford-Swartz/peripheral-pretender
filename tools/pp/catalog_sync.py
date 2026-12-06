# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Wave 0 Catalog Sync: build a unified, machine-readable catalog of Microchip dev tools.

Merges primary sources into `catalog/devtools.yaml` and `docs/research/devtools-catalog.md`:
  1. Existing `playbooks/board-targets.yaml` (preserving `status: done`, `checked`, `demand`)
  2. Local `~/.mchp_packs/index.idx` (53 MB official Microchip pack index -> exact pack, version, core, family)
  3. GitHub `Microchip-MPLAB-Harmony/bsp` (`readme.md` + `boards/` -> 121 official 32-bit dev boards)
  4. GitHub `zephyrproject-rtos/zephyr` (`boards/microchip/*`, `boards/atmel/*`, `boards/shields/mikroe_*`)
  5. Curated carriers / Explorers / Xplained Pro Wings

Run:
  py -m tools.pp.catalog_sync
"""

from __future__ import annotations

import argparse
import base64
import json
import re
import subprocess
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import yaml

from .engines import CORE_TO_WAVE

ROOT = Path(__file__).resolve().parents[2]
BOARD_TARGETS = ROOT / "playbooks" / "board-targets.yaml"
PACK_INDEX = Path.home() / ".mchp_packs" / "index.idx"
OUT_YAML = ROOT / "catalog" / "devtools.yaml"
OUT_MD = ROOT / "docs" / "research" / "devtools-catalog.md"

CARRIERS_AND_WINGS = [
    {"id": "EV58G97A", "name": "Curiosity Nano Explorer", "category": "carrier", "connectors": ["cnano_header", "mikrobus_1", "mikrobus_2"], "parts": ["SSD1306", "MCP9808", "ATECC608B", "MCP23008", "VEML3328"], "wave": 2},
    {"id": "AC164162", "name": "Curiosity Nano Base for Click Boards", "category": "carrier", "connectors": ["cnano_header", "mikrobus_1", "mikrobus_2", "mikrobus_3", "xpro_ext"], "parts": [], "wave": 2},
    {"id": "ATMBUSADAPTER-XPRO", "name": "mikroBUS Xplained Pro Adapter", "category": "carrier", "connectors": ["xpro_ext", "mikrobus_1"], "parts": ["ATSHA204A"], "wave": 2},
    {"id": "DM240001-2", "name": "Explorer 16/32 Development Board", "category": "carrier", "connectors": ["pim_100", "mikrobus_1", "mikrobus_2", "pictail_plus"], "parts": ["25LC256", "TC1047A"], "wave": 2},
    {"id": "ATOLED1-XPRO", "name": "OLED1 Xplained Pro Wing", "category": "wing", "connectors": ["xpro_ext"], "parts": ["SSD1306", "ATSHA204A"], "wave": 2},
    {"id": "ATIO1-XPRO", "name": "I/O1 Xplained Pro Wing", "category": "wing", "connectors": ["xpro_ext"], "parts": ["AT30TSE758", "SD_CARD", "ATSHA204A"], "wave": 2},
    {"id": "ATQT1-XPRO", "name": "QT1 Xplained Pro Mutual-Cap Wing", "category": "wing", "connectors": ["xpro_ext"], "parts": ["PTC_SLIDER", "ATSHA204A"], "wave": 2},
    {"id": "ATWINC1500-XPRO", "name": "WINC1500 Wi-Fi Xplained Pro Wing", "category": "wing", "connectors": ["xpro_ext"], "parts": ["ATWINC1500"], "wave": 2},
    {"id": "ATCRYPTOAUTH-XPRO-B", "name": "CryptoAuth Xplained Pro Wing", "category": "wing", "connectors": ["xpro_ext"], "parts": ["ATECC608B", "ATSHA204A"], "wave": 2},
]


def _ver_tuple(v: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", v)[:4])


def load_pack_device_index(idx_path: Path) -> dict[str, dict[str, str]]:
    """Parse ~/.mchp_packs/index.idx once -> {DEVICE_UPPER: {pack, version, core, family}}.

    Strictly prefers `*_DFP` device family packs (and highest version) over tool packs (`*_TP`).
    """
    if not idx_path.is_file():
        return {}
    dev_map: dict[str, dict[str, str]] = {}
    cur_pack = ""
    cur_ver = ""
    for event, elem in ET.iterparse(str(idx_path), events=("start", "end")):
        tag = elem.tag.split("}")[-1]
        if event == "start" and tag == "pdsc":
            cur_pack = elem.attrib.get("{http://packs.download.atmel.com/pack-idx-atmel-extension}name") or elem.attrib.get("name", "").replace("Microchip.", "").replace(".pdsc", "")
            cur_ver = elem.attrib.get("version", "")
        elif event == "end" and tag == "device":
            name = elem.attrib.get("name", "").strip()
            if name and cur_pack.endswith("_DFP"):
                key = name.upper()
                prev = dev_map.get(key)
                if prev is None or _ver_tuple(cur_ver) > _ver_tuple(prev["version"]):
                    dev_map[key] = {
                        "device": name,
                        "pack": cur_pack,
                        "version": cur_ver,
                        "core": elem.attrib.get("core", ""),
                        "family": elem.attrib.get("family", ""),
                    }
            elem.clear()
        elif event == "end" and tag == "pdsc":
            elem.clear()
    return dev_map


def _gh_json(endpoint: str) -> Any:
    r = subprocess.run(["gh", "api", endpoint], capture_output=True, text=True)
    if r.returncode != 0:
        return None
    return json.loads(r.stdout)


def fetch_harmony_bsp_boards() -> list[dict[str, str]]:
    """Fetch Harmony v3 BSP board list from readme.md (Sl.No | BSP Folder | Board Name + PartNo URL | MCU) + boards/."""
    out: list[dict[str, str]] = []
    seen_slugs: set[str] = set()
    rd = _gh_json("repos/Microchip-MPLAB-Harmony/bsp/contents/readme.md")
    if rd and "content" in rd:
        txt = base64.b64decode(rd["content"]).decode("utf-8", errors="replace")
        for line in txt.splitlines():
            if not line.strip().startswith("|") or "---" in line:
                continue
            cols = [c.strip() for c in line.strip().strip("|").split("|")]
            if len(cols) >= 4 and cols[0].isdigit():
                slug = cols[1].strip()
                raw_board = cols[2].strip()
                mcu = cols[3].strip().split()[0].strip() if cols[3].strip() else ""
                m_url = re.search(r"\((https?://[^)]+)\)", raw_board)
                url = m_url.group(1) if m_url else ""
                name = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", raw_board).strip()
                # Extract official order code from URL tail or board text (e.g. EV10N93A, DM320106, ATSAMD21-XPRO)
                m_kit = re.search(r"/([A-Za-z]{2}[0-9A-Za-z-]+)$", url.rstrip("/"))
                kit_id = m_kit.group(1).upper() if m_kit else f"BSP_{slug.upper()}"
                seen_slugs.add(slug.lower())
                out.append({
                    "kit": kit_id,
                    "name": name,
                    "device": mcu,
                    "bsp_slug": slug,
                    "url": url,
                    "source": "harmony_bsp_readme",
                })

    dirs = _gh_json("repos/Microchip-MPLAB-Harmony/bsp/contents/boards") or []
    for item in dirs:
        if item.get("type") != "dir":
            continue
        slug = item["name"]
        if slug in ("config", "default", "mc_board", "mc_device") or slug.lower() in seen_slugs:
            continue
        out.append({"kit": f"BSP_{slug.upper()}", "name": slug.replace("_", " ").title(), "device": "", "bsp_slug": slug, "source": "harmony_bsp_dir"})
    return out


def fetch_zephyr_microchip_boards() -> tuple[list[dict[str, str]], list[str]]:
    """Fetch Zephyr Microchip + Atmel board directories and MIKROE Click shields."""
    boards: list[dict[str, str]] = []
    for root_path in ("boards/microchip", "boards/microchip/pic32c", "boards/microchip/sam", "boards/atmel/sam", "boards/atmel/sam0"):
        arr = _gh_json(f"repos/zephyrproject-rtos/zephyr/contents/{root_path}") or []
        for item in arr:
            if item.get("type") != "dir":
                continue
            nm = item["name"]
            if nm in ("common", "pic32c", "sam", "sam0"):
                continue
            core_hint = "RISC-V" if ("mpfs" in nm or "pic64gx" in nm or "miv" in nm) else ""
            boards.append({
                "kit": f"ZEPHYR_{nm.upper()}",
                "name": nm.replace("_", " "),
                "zephyr_path": f"{root_path}/{nm}",
                "core_hint": core_hint,
                "source": "zephyr",
            })

    shields_arr = _gh_json("repos/zephyrproject-rtos/zephyr/contents/boards/shields") or []
    mikroe_shields = sorted(
        x["name"] for x in shields_arr if x.get("type") == "dir" and x["name"].startswith("mikroe_")
    )
    return boards, mikroe_shields


def infer_core_from_name(device: str, name: str, core_hint: str = "") -> str:
    if core_hint:
        return core_hint
    s = f"{device} {name}".upper()
    if any(k in s for k in ("PIC64GX", "MPFS", "POLARFIRE", "MIV")):
        return "RISC-V"
    if any(k in s for k in ("SAM9X", "SAMA5", "SAMA7")):
        return "MPU"
    if "DSPIC33AK" in s:
        return "33Axxx"
    if any(k in s for k in ("DSPIC", "PIC24")):
        return "dsPIC"
    if any(k in s for k in ("PIC18", "PIC16", "PIC12")):
        return "18xxxx" if "PIC18" in s else "16Exxx"
    if any(k in s for k in ("PIC32MX", "PIC32MZ", "PIC32MK", "PIC32MM", "WFI32")):
        return "32xxxx"
    if any(k in s for k in ("PIC32CZ", "SAME70", "SAMV71", "SAMS70")):
        return "Cortex-M7"
    if any(k in s for k in ("PIC32CK",)):
        return "Cortex-M33"
    if any(k in s for k in ("PIC32CM5164L", "PIC32CM5112", "SAML10", "SAML11")):
        return "Cortex-M23"
    if any(k in s for k in ("SAME5", "SAMD5", "SAMG5", "SAM4", "PIC32CX", "WBZ", "CEC17", "MEC15", "MEC17")):
        return "Cortex-M4F"
    if any(k in s for k in ("PIC32CM", "SAMD2", "SAMD1", "SAMC2", "SAML2", "SAMR2", "SAMR3", "SAMW2", "WLR", "SAMHA")):
        return "Cortex-M0+"
    if any(k in s for k in ("AVR", "ATMEGA", "ATTINY")):
        return "AVR8X"
    return "unknown"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--offline", action="store_true", help="Skip GitHub API lookups; use local files only")
    args = ap.parse_args()

    print("1/4 Loading local ~/.mchp_packs/index.idx ...", flush=True)
    dev_idx = load_pack_device_index(PACK_INDEX)
    print(f"    Indexed {len(dev_idx):,} unique Microchip devices from pack index.", flush=True)

    print("2/4 Loading existing playbooks/board-targets.yaml ...", flush=True)
    bt = yaml.safe_load(BOARD_TARGETS.read_text(encoding="utf-8"))
    kits_by_id: dict[str, dict[str, Any]] = {}
    known_names_norm: set[str] = set()

    def norm_key(s: str) -> str:
        return re.sub(r"[^a-z0-9]+", "", s.lower())

    for row in bt.get("kits", []):
        kid = str(row["kit"]).strip()
        dev = str(row.get("device", "")).strip()
        di = dev_idx.get(dev.upper(), {})
        core = di.get("core") or infer_core_from_name(dev, row.get("name", ""))
        wave_num, wave_label, engine = CORE_TO_WAVE.get(core, (7, "Wave 7: Other / Triage", "tbd"))
        kits_by_id[kid] = {
            "kit": kid,
            "name": row.get("name", kid),
            "device": dev,
            "pack": di.get("pack", ""),
            "pack_version": di.get("version", ""),
            "core": core,
            "status": row.get("status", "target"),
            "checked": bool(row.get("checked", False)),
            "demand": row.get("demand", ""),
            "wave": wave_num,
            "wave_label": wave_label,
            "engine": engine,
            "sources": ["board-targets.yaml"],
        }
        known_names_norm.add(norm_key(row.get("name", "")))
        if dev:
            known_names_norm.add(norm_key(dev))

    mikroe_shields: list[str] = []
    if not args.offline:
        print("3/4 Syncing Harmony BSP + Zephyr Microchip catalogs via GitHub API ...", flush=True)
        h_boards = fetch_harmony_bsp_boards()
        z_boards, mikroe_shields = fetch_zephyr_microchip_boards()
        print(f"    Harmony BSP raw entries: {len(h_boards)} | Zephyr Microchip boards: {len(z_boards)} | MIKROE shields: {len(mikroe_shields)}", flush=True)

        # Merge Harmony entries not already matched by kit ID or board name
        for hb in h_boards:
            kid = hb["kit"]
            nk = norm_key(hb["name"])
            if kid in kits_by_id:
                if hb["source"] not in kits_by_id[kid]["sources"]:
                    kits_by_id[kid]["sources"].append(hb["source"])
                continue
            if nk in known_names_norm:
                continue
            dev = hb.get("device", "")
            di = dev_idx.get(dev.upper(), {})
            core = di.get("core") or infer_core_from_name(dev, hb["name"])
            wave_num, wave_label, engine = CORE_TO_WAVE.get(core, (7, "Wave 7: Other / Triage", "tbd"))
            kits_by_id[kid] = {
                "kit": kid,
                "name": hb["name"],
                "device": dev,
                "pack": di.get("pack", ""),
                "pack_version": di.get("version", ""),
                "core": core,
                "status": "catalog",
                "checked": False,
                "demand": "",
                "wave": wave_num,
                "wave_label": wave_label,
                "engine": engine,
                "sources": [hb["source"]],
            }
            known_names_norm.add(nk)

        for zb in z_boards:
            kid = zb["kit"]
            nk = norm_key(zb["name"])
            if nk in known_names_norm:
                continue
            core = infer_core_from_name("", zb["name"], zb.get("core_hint", ""))
            wave_num, wave_label, engine = CORE_TO_WAVE.get(core, (7, "Wave 7: Other / Triage", "tbd"))
            kits_by_id[kid] = {
                "kit": kid,
                "name": zb["name"],
                "device": "",
                "pack": "",
                "pack_version": "",
                "core": core,
                "status": "catalog",
                "checked": False,
                "demand": "",
                "wave": wave_num,
                "wave_label": wave_label,
                "engine": engine,
                "zephyr_path": zb["zephyr_path"],
                "sources": ["zephyr"],
            }
            known_names_norm.add(nk)

    # Automatically mark any kit that has a live board.json in tools/pp_web/boards/,
    # and ensure every live onboarded board appears in the master catalog.
    live_boards_dir = ROOT / "tools" / "pp_web" / "boards"
    live_by_id: dict[str, dict[str, Any]] = {}
    for p in sorted(live_boards_dir.glob("*/board.json")):
        try:
            live_by_id[p.parent.name.lower()] = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            live_by_id[p.parent.name.lower()] = {"id": p.parent.name}
    existing_lower = {k.lower() for k in kits_by_id}
    for krow in kits_by_id.values():
        if krow["kit"].lower() in live_by_id:
            krow["status"] = "done"
    for lid, bdata in live_by_id.items():
        if lid in existing_lower:
            continue
        dev = str(bdata.get("device", "")).strip()
        di = dev_idx.get(dev.upper(), {})
        core = di.get("core") or infer_core_from_name(dev, bdata.get("name", lid))
        wave_num, wave_label, engine = CORE_TO_WAVE.get(core, (7, "Wave 7: Other / Triage", "tbd"))
        kid = lid.upper()
        kits_by_id[kid] = {
            "kit": kid,
            "name": bdata.get("name", kid),
            "device": dev.upper() if dev else "",
            "pack": di.get("pack", ""),
            "pack_version": di.get("version", ""),
            "core": core,
            "status": "done",
            "checked": False,
            "demand": "",
            "wave": wave_num,
            "wave_label": wave_label,
            "engine": engine,
            "sources": ["tools/pp_web/boards"],
        }

    print("4/4 Writing catalog/devtools.yaml and docs/research/devtools-catalog.md ...", flush=True)
    OUT_YAML.parent.mkdir(parents=True, exist_ok=True)
    kits_sorted = sorted(kits_by_id.values(), key=lambda x: (x["wave"], 0 if x["status"] == "done" else 1, x["kit"]))
    doc = {
        "summary": {
            "total_kits": len(kits_sorted),
            "done_kits": sum(1 for k in kits_sorted if k["status"] == "done"),
            "target_or_catalog_kits": sum(1 for k in kits_sorted if k["status"] != "done"),
            "carriers_and_wings": len(CARRIERS_AND_WINGS),
            "zephyr_mikroe_shields": len(mikroe_shields),
            "pack_index_devices": len(dev_idx),
        },
        "kits": kits_sorted,
        "carriers_and_wings": CARRIERS_AND_WINGS,
        "zephyr_mikroe_shields": mikroe_shields,
    }
    OUT_YAML.write_text(yaml.safe_dump(doc, sort_keys=False, width=140), encoding="utf-8", newline="\n")

    # Render crisp markdown report
    by_wave: dict[int, list[dict]] = defaultdict(list)
    for k in kits_sorted:
        by_wave[k["wave"]].append(k)
    md = [
        "# Microchip Dev Tools Master Catalog (Auto-Synced)",
        "",
        f"Generated by `py -m tools.pp.catalog_sync` from `playbooks/board-targets.yaml`, `~/.mchp_packs/index.idx` ({len(dev_idx):,} devices), Harmony BSP, and Zephyr.",
        "",
        f"- **Total MCU/MPU/SoC Kits Indexed:** **{len(kits_sorted)}** (**{doc['summary']['done_kits']} done**, **{doc['summary']['target_or_catalog_kits']} remaining**)",
        f"- **Carriers & Wings (Wave 2):** **{len(CARRIERS_AND_WINGS)}** + **{len(mikroe_shields)}** Zephyr MIKROE Click shields",
        "",
        "## Breakdown by Execution Wave",
        "",
        "| Wave | Scope | Engine | Done | Remaining | Total |",
        "| --- | --- | --- | ---: | ---: | ---: |",
    ]
    for w in sorted(by_wave):
        grp = by_wave[w]
        done_c = sum(1 for x in grp if x["status"] == "done")
        rem_c = len(grp) - done_c
        lbl = grp[0]["wave_label"]
        engs = ", ".join(sorted({x["engine"] for x in grp}))
        md.append(f"| Wave {w} | {lbl} | `{engs}` | {done_c} | {rem_c} | {len(grp)} |")

    md.append("")
    md.append("## Remaining High-Leverage Kits (Wave 1: Already-Supported Arm / AVR / RISC-V Engines)")
    md.append("")
    md.append("| Kit | Name | Device | Core | Engine | Source |")
    md.append("| --- | --- | --- | --- | --- | --- |")
    for k in by_wave.get(1, []):
        if k["status"] == "done":
            continue
        md.append(f"| `{k['kit']}` | {k['name']} | `{k['device']}` | {k['core']} | `{k['engine']}` | {', '.join(k['sources'])} |")

    OUT_MD.write_text("\n".join(md) + "\n", encoding="utf-8", newline="\n")
    print(f"DONE -> {OUT_YAML} ({len(kits_sorted)} kits) and {OUT_MD}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
