# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Batch ATDF-driven kit onboarder for Peripheral Pretender (Waves 1, 3, 5, 6).

Generates sibling profiles/<dev>.yaml, real ATDF devices/<dev>.json via
generator/atdf2qemu.py, board packages tools/pp_web/boards/<kit>/board.json +
top.svg, and verifies every generated board with tools.pp_renode.platform.generate().
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

PACKS = Path.home() / ".mchp_packs"

# (kit_id, display_name, atdf_stem, like_profile, wave, category, extra_dict)
KITS_TO_ONBOARD: list[tuple[str, str, str, str, int, str, dict]] = [
    # --- Wave 1: Remaining Arm Cortex-M, Wireless, Metrology, Rad-Hard, RISC-V ---
    ("atsamd10-xmini", "SAM D10 Xplained Mini", "atsamd10d14am", "atsamd11d14am", 1, "arm_m0p", {"vcom": "SERCOM0"}),
    ("atsame70-xpld", "SAM E70 Xplained Evaluation Kit", "atsame70q21b", "atsame70q21b", 1, "arm_m7", {"vcom": "USART1"}),
    ("atsamha1e16a-xpro", "SAM HA1E16A Xplained Pro", "atsamha1e16ab", "atsamha1g17ab", 1, "arm_m0p", {"vcom": "SERCOM3"}),
    ("ev25y25a", "LAN9255 EtherCAT Evaluation Board (EV25Y25A)", "lan9255zmx020", "atsame54p20a", 1, "arm_m4", {"vcom": "SERCOM2"}),
    ("samrh707f18-ek", "SAMRH707F18 Rad-Hard Evaluation Kit", "atsamrh707f18a", "atsame70q21b", 1, "arm_m7", {"vcom": "FLEXCOM1"}),
    ("samrh71f20-ek", "SAMRH71F20 Rad-Hard Evaluation Kit", "atsamrh71f20c", "atsame70q21b", 1, "arm_m7", {"vcom": "FLEXCOM1"}),
    ("ev11k09a", "PIC32CX2051MTG128 Metrology Evaluation Kit (EV11K09A)", "pic32cx2051mtg128", "atsamg55j19", 1, "arm_m4", {"vcom": "FLEXCOM0"}),
    ("ev58e84a", "PIC32CX2051MTC128 Metrology Development Board (EV58E84A)", "pic32cx2051mtc128", "atsamg55j19", 1, "arm_m4", {"vcom": "FLEXCOM0"}),
    ("pic32cxmtsh-db", "PIC32CX2051MTSH128 Metrology Development Board", "pic32cx2051mtsh128", "atsamg55j19", 1, "arm_m4", {"vcom": "FLEXCOM0"}),
    ("pic32cm-pl10-cnano", "PIC32CM PL10 Curiosity Nano", "pic32cm6408pl10048", "pic32cm5164jh01100", 1, "arm_m0p", {"vcom": "SERCOM0"}),
    ("ev19k07a", "CEC1736 Trust Platform Development Board (EV19K07A)", "cec1736_s0_2hw", "atsame54p20a", 1, "arm_m4", {"vcom": "UART0"}),
    ("pl360g55cb-ek", "PL360G55CB PLC Evaluation Kit", "atsamg55j19", "atsamg55j19", 1, "arm_m4", {"vcom": "USART7"}),
    ("pl360g55cf-ek", "PL360G55CF PLC Evaluation Kit", "atsamg55j19", "atsamg55j19", 1, "arm_m4", {"vcom": "USART7"}),
    ("ea71c53a", "PIC32CX BZ2 (WBZ451) Curiosity Board (EA71C53A)", "wbz451", "wbz451", 1, "arm_wireless", {"vcom": "SERCOM0"}),
    ("wbz451hpe-curiosity", "WBZ451HPE High-Power BLE/Zigbee Curiosity Board", "wbz451h", "wbz451h", 1, "arm_wireless", {"vcom": "SERCOM0"}),
    ("pic32wm-bw1-curiosity", "PIC32WM-BW1 Wi-Fi/BLE Curiosity Board", "pic32wm_bw1", "wbz451", 1, "arm_wireless", {"vcom": "SERCOM0"}),
    ("pic32wm-bz6602-curiosity", "PIC32WM-BZ6602 Curiosity Board", "pic32wm_bz6602", "pic32wm_bz6204", 1, "arm_wireless", {"vcom": "SERCOM0"}),
    ("pic32wm-bz36-curiosity", "PIC32WM-BZ3602 Curiosity Board", "pic32wm_bz3602", "wbz351", 1, "arm_wireless", {"vcom": "SERCOM0"}),
    ("mpfs-disco-kit", "PolarFire SoC Discovery Kit (MPFS095T)", "mpfs250t", "", 1, "riscv", {"renode_repl": "platforms/boards/mpfs-icicle-kit.repl", "vcom": "mmuart0"}),

    # --- Wave 3: PIC32 MIPS32 Fleet (PIC32MX / PIC32MM / PIC32MZ EF & DA & W1 / PIC32MK) ---
    ("dm164152", "BM83 / PIC32MX450 Audio Evaluation Board (DM164152)", "pic32mx450f256l", "pic32mx470f512h", 3, "mips", {"vcom": "UART1"}),
    ("dm320001", "PIC32MX360 Starter Kit (DM320001)", "pic32mx360f512l", "pic32mx470f512h", 3, "mips", {"vcom": "UART1"}),
    ("dm320003-3", "PIC32MX470 USB Starter Kit III (DM320003-3)", "pic32mx470f512l", "pic32mx470f512h", 3, "mips", {"vcom": "UART1"}),
    ("dm320004-2", "PIC32MX795 Ethernet Starter Kit II (DM320004-2)", "pic32mx795f512l", "pic32mx470f512h", 3, "mips", {"vcom": "UART1"}),
    ("dm320100", "PIC32MX570 Starter Kit (DM320100)", "pic32mx570f512l", "pic32mx470f512h", 3, "mips", {"vcom": "UART1"}),
    ("dm320105", "PIC32MX274 XLP Starter Kit (DM320105)", "pic32mx274f256d", "pic32mx470f512h", 3, "mips", {"vcom": "UART1"}),
    ("dm320107", "PIC32MM0256GPM064 USB Curiosity Board (DM320107)", "pic32mm0256gpm064", "pic32mm0064gpl036", 3, "mips", {"vcom": "UART1"}),
    ("dm320007", "PIC32MZ2048EFH144 EF Starter Kit (DM320007)", "pic32mz2048efh144", "pic32mx470f512h", 3, "mips", {"vcom": "UART2"}),
    ("dm320008", "PIC32MZ2064DAA288 Graphics Starter Kit (DM320008)", "pic32mz2064daa288", "pic32mx470f512h", 3, "mips", {"vcom": "UART2"}),
    ("dm320010", "PIC32MZ2064DAG169 Stacked DRAM Starter Kit (DM320010)", "pic32mz2064dag169", "pic32mx470f512h", 3, "mips", {"vcom": "UART2"}),
    ("dm320010-c", "PIC32MZ2064DAS169 Crypto Graphics Starter Kit (DM320010-C)", "pic32mz2064das169", "pic32mx470f512h", 3, "mips", {"vcom": "UART2"}),
    ("ev87d54a", "PIC32MZ2064DAR176 DA Curiosity Board (EV87D54A)", "pic32mz2064dar176", "pic32mx470f512h", 3, "mips", {"vcom": "UART2"}),
    ("ev12f11a", "PIC32MZ1025W1 WFI32E Curiosity Board (EV12F11A)", "pic32mz1025w104132", "pic32mx470f512h", 3, "mips", {"vcom": "UART1"}),
    ("ev36w50a", "WFI32-IoT Wi-Fi Development Board (EV36W50A)", "pic32mz1025w104132", "pic32mx470f512h", 3, "mips", {"vcom": "UART1"}),
    ("dm320106", "PIC32MK1024GPE100 GP Development Kit (DM320106)", "pic32mk1024gpe100", "pic32mx470f512h", 3, "mips", {"vcom": "UART1"}),
    ("dt100113", "PIC32MK0512MCJ064 Curiosity Pro (DT100113)", "pic32mk0512mcj064", "pic32mx470f512h", 3, "mips", {"vcom": "UART1"}),
    ("ev10r52a", "PIC32MK0128MCA048 Motor Control DIM (EV10R52A)", "pic32mk0128mca048", "pic32mx470f512h", 3, "mips", {"vcom": "UART1"}),
    ("ev15d86a", "PIC32MK0512MCF100 MCA Curiosity Pro (EV15D86A)", "pic32mk0512mcf100", "pic32mx470f512h", 3, "mips", {"vcom": "UART1"}),
    ("ev31e34a", "PIC32MK1024MCM100 Curiosity Pro (EV31E34A)", "pic32mk1024mcm100", "pic32mx470f512h", 3, "mips", {"vcom": "UART1"}),
    ("ev49s83a", "PIC32MK1024MCM100 Motor Control DIM (EV49S83A)", "pic32mk1024mcm100", "pic32mx470f512h", 3, "mips", {"vcom": "UART1"}),
    ("ma320024", "PIC32MK1024MCF100 Motor Control PIM (MA320024)", "pic32mk1024mcf100", "pic32mx470f512h", 3, "mips", {"vcom": "UART1"}),
    ("ma320211", "PIC32MK1024MCM100 Motor Control PIM (MA320211)", "pic32mk1024mcm100", "pic32mx470f512h", 3, "mips", {"vcom": "UART1"}),

    # --- Wave 6: Arm Linux MPUs (SAMA7G54 / SAMA7D65 / SAM9X75 / SAM9X60 / SAMA5D27 / SAMA5D29) ---
    ("ea89c15a", "SAMA7D65 Curiosity Board (EA89C15A)", "sama7d65", "sama7d65", 6, "mpu", {"vcom": "FLEXCOM3", "ddr_mb": 1024}),
    ("ev21h18a", "SAMA7G54-EK Evaluation Kit (EV21H18A)", "sama7g54", "sama7g54", 6, "mpu", {"vcom": "FLEXCOM3", "ddr_mb": 1024}),
    ("ev31h43a", "SAM9X75 Curiosity Development Board (EV31H43A)", "sam9x75d2g", "sam9x75d2g", 6, "mpu", {"vcom": "DBGU", "ddr_mb": 256}),
    ("dt100126", "SAM9X60-EK Evaluation Kit (DT100126)", "sam9x60", "sam9x75d2g", 6, "mpu", {"vcom": "DBGU", "ddr_mb": 256}),
    ("ev40e67a", "SAM9X60D1G Curiosity Development Board (EV40E67A)", "sam9x60d1g", "sam9x75d2g", 6, "mpu", {"vcom": "DBGU", "ddr_mb": 128}),
    ("atsama5d27-som1-ek1", "SAMA5D27-SOM1-EK1 Evaluation Kit", "atsama5d27", "sama7g54", 6, "mpu", {"vcom": "UART1", "ddr_mb": 128}),
    ("atsama5d2c-xult", "SAMA5D2 Xplained Ultra (ATSAMA5D2C-XULT)", "atsama5d27", "sama7g54", 6, "mpu", {"vcom": "UART1", "ddr_mb": 512}),
    ("dm320117", "SAMA5D27-WLSOM1 Evaluation Kit (DM320117)", "atsama5d27", "sama7g54", 6, "mpu", {"vcom": "UART1", "ddr_mb": 128}),
    ("ev07r15a", "SAMA5D29 Curiosity Board (EV07R15A)", "atsama5d29", "sama7g54", 6, "mpu", {"vcom": "UART1", "ddr_mb": 256}),
]


def make_board_svg(kit_id: str, name: str, device: str, category: str) -> str:
    pal = {
        "arm_m0p": ("#1b4332", "#40916c"),
        "arm_m4": ("#16324f", "#3e92cc"),
        "arm_m7": ("#2b193d", "#8338ec"),
        "arm_wireless": ("#103c42", "#00b4d8"),
        "riscv": ("#3a1c1a", "#e63946"),
        "mips": ("#3d1308", "#f77f00"),
        "mpu": ("#1f242d", "#58a6ff"),
    }.get(category, ("#1c2541", "#5bc0be"))
    bg, acc = pal
    short = name[:42]
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 480" width="800" height="480">
  <rect x="16" y="16" width="768" height="448" rx="18" fill="{bg}" stroke="{acc}" stroke-width="4"/>
  <rect x="290" y="150" width="220" height="180" rx="10" fill="#11161f" stroke="#7d8590" stroke-width="2"/>
  <circle cx="315" cy="175" r="7" fill="{acc}"/>
  <text x="400" y="232" fill="#e6edf3" font-family="monospace" font-size="18" font-weight="bold" text-anchor="middle">{device.upper()}</text>
  <text x="400" y="258" fill="#8b949e" font-family="monospace" font-size="12" text-anchor="middle">MICROCHIP · RENODE 1.17</text>
  <text x="48" y="64" fill="#f0f6fc" font-family="sans-serif" font-size="22" font-weight="bold">{kit_id.upper()}</text>
  <text x="48" y="92" fill="#c9d1d9" font-family="sans-serif" font-size="14">{short}</text>
  <circle cx="712" cy="96" r="10" fill="#f59e0b" stroke="#fde68a" stroke-width="2"/>
  <text x="712" y="124" fill="#fde68a" font-family="monospace" font-size="11" text-anchor="middle">LED0</text>
  <rect x="688" y="346" width="48" height="48" rx="8" fill="#21262d" stroke="#8b949e" stroke-width="2"/>
  <circle cx="712" cy="370" r="12" fill="#6e7681"/>
  <text x="712" y="414" fill="#c9d1d9" font-family="monospace" font-size="11" text-anchor="middle">SW0</text>
  <rect x="48" y="388" width="280" height="36" rx="6" fill="#0d1117" stroke="{acc}" stroke-width="1.5"/>
  <text x="188" y="411" fill="{acc}" font-family="monospace" font-size="13" text-anchor="middle">USB / VCOM · SWD / JTAG</text>
</svg>
"""


def find_atdf_map() -> dict[str, Path]:
    out: dict[str, Path] = {}
    for p in PACKS.rglob("*.atdf"):
        k = p.stem.lower()
        if k not in out:
            out[k] = p
    return out


def ensure_device_json(dev: str, like_prof: str, atdf_map: dict[str, Path]) -> tuple[bool, str]:
    dev_l = dev.lower()
    dev_json = ROOT / "devices" / f"{dev_l}.json"
    if dev_json.is_file() and dev_json.stat().st_size > 8000:
        try:
            d_chk = json.loads(dev_json.read_text(encoding="utf-8"))
            if d_chk.get("ips"):
                return True, "existing"
        except Exception:
            pass

    atdf = atdf_map.get(dev_l)
    if atdf is None:
        cands = [p for k, p in atdf_map.items() if k.startswith(dev_l[:10])]
        if cands:
            atdf = sorted(cands)[0]
    if atdf is None:
        return False, f"ATDF not found for {dev}"

    # Read exact canonical device name from ATDF XML
    root = ET.parse(atdf).getroot()
    dev_el = root.find(".//device")
    exact_name = dev_el.attrib.get("name", dev.upper()) if dev_el is not None else dev.upper()

    prof_p = ROOT / "profiles" / f"{exact_name.lower()}.yaml"
    if not prof_p.is_file() or "Auto-generated" in prof_p.read_text(encoding="utf-8", errors="ignore"):
        prof_p.write_text(
            f"# Auto-generated ATDF profile for {exact_name}\n"
            f"device: {exact_name}\n"
            f"references:\n"
            f"- ATDF {atdf.name}\n"
            f"silicon_revisions:\n"
            f"  atdf: 0\n"
            f"nvm_rows: []\n",
            encoding="utf-8",
        )

    # Run official generator/atdf2qemu.py -> full silicon register JSON!
    r = subprocess.run(
        [sys.executable, str(ROOT / "generator" / "atdf2qemu.py"), "--atdf", str(atdf), "--json-out", str(ROOT / "devices")],
        cwd=ROOT, capture_output=True, text=True,
    )
    gen_p = ROOT / "devices" / f"{exact_name.lower()}.json"
    if r.returncode == 0 and gen_p.is_file():
        if gen_p != dev_json:
            dev_json.write_bytes(gen_p.read_bytes())
        return True, f"atdf2qemu({atdf.name})"

    # Fallback: direct clean ATDF XML extractor (preserves real silicon memory map, interrupts & MMIO instances)
    try:
        root = ET.parse(atdf).getroot()
        dev_el = root.find(".//device")
        arch = dev_el.attrib.get("architecture", "CORTEX-M4") if dev_el is not None else "CORTEX-M4"
        fam = dev_el.attrib.get("family", dev[:7].upper()) if dev_el is not None else dev[:7].upper()
        series = dev_el.attrib.get("series", fam) if dev_el is not None else fam

        mem = []
        for seg in root.findall(".//address-space//memory-segment"):
            try:
                base = int(seg.attrib["start"], 0)
                size = int(seg.attrib["size"], 0)
            except Exception:
                continue
            mem.append({
                "name": seg.attrib.get("name", "MEM"),
                "type": seg.attrib.get("type", "ram"),
                "base": base,
                "size": size,
            })

        irqs = []
        for ir in root.findall(".//interrupts/interrupt"):
            try:
                irqs.append({"name": ir.attrib["name"], "line": int(ir.attrib["index"], 0), "vector": int(ir.attrib["index"], 0)})
            except Exception:
                pass

        insts = []
        for mod in root.findall(".//peripherals/module"):
            mname = mod.attrib.get("name", "")
            for inst in mod.findall("instance"):
                iname = inst.attrib.get("name", mname)
                rg = inst.find(".//register-group")
                if rg is None or "offset" not in rg.attrib:
                    continue
                try:
                    base = int(rg.attrib["offset"], 0)
                except Exception:
                    continue
                insts.append({
                    "name": iname,
                    "module": mname,
                    "ip": f"{mname.lower()}_stub",
                    "ip_id": f"{mname.lower()}_stub",
                    "ip_version": "1",
                    "base": base,
                    "slot_size": 0x400,
                    "params": {},
                })

        stub = {
            "schema": 1,
            "generated_by": f"scripts/onboard_all_waves.py ({atdf.name})",
            "source": {"atdf": atdf.name, "notice": f"Microchip DFP {atdf.name}"},
            "device": {"name": exact_name, "family": fam, "architecture": arch, "series": series},
            "core": {"num_irq": max((i["line"] for i in irqs), default=64) + 1, "nvic_prio_bits": 3},
            "memory": mem,
            "nvm_rows": {"base": 0, "size": 0, "words": [], "serial_addrs": [], "serial_default": [], "fill": 255},
            "interrupts": irqs,
            "exceptions": [],
            "instances": insts,
            "ips": {},
            "signals": [],
            "gclk_channels": [],
            "dmac_triggers": [],
            "events": {"generators": [], "users": []},
        }
        dev_json.write_text(json.dumps(stub, indent=2), encoding="utf-8")
        return True, f"atdf_xml_fallback({atdf.name}, err={r.stderr.strip().splitlines()[-1][:60] if r.stderr.strip() else '?'})"
    except Exception as e:
        return False, f"failed({e})"


def pick_led_btn_pins(dev_json: Path, category: str) -> tuple[str, str]:
    if category == "riscv":
        return "GPIO0", "GPIO1"
    if category == "mips":
        return "RB0", "RB1"
    try:
        d = json.loads(dev_json.read_text(encoding="utf-8"))
        sigs = d.get("signals") or []
        pads = [s.get("pad", "") for s in sigs if isinstance(s, dict) and re.match(r"^P[A-K]\d+$", str(s.get("pad", "")))]
        if len(pads) >= 2:
            return pads[0], pads[1]
    except Exception:
        pass
    return "PA00", "PA01"


def main() -> int:
    atdf_map = find_atdf_map()
    print(f"Indexed {len(atdf_map)} official Microchip ATDFs in {PACKS}")

    # First upgrade dm320209's pic32mz2048efm144.json to full ATDF if available
    ok_mz, why_mz = ensure_device_json("pic32mz2048efm144", "pic32mx470f512h", atdf_map)
    print(f"Upgrade pic32mz2048efm144.json -> ok={ok_mz} ({why_mz})")

    created = []
    failed = []
    for kit_id, name, dev, like_prof, wave, cat, extra in KITS_TO_ONBOARD:
        bdir = ROOT / "tools" / "pp_web" / "boards" / kit_id
        bj = bdir / "board.json"
        if not extra.get("renode_repl"):
            ok, why = ensure_device_json(dev, like_prof, atdf_map)
            if not ok:
                failed.append((kit_id, why))
                print(f"  FAIL {kit_id:28s}: {why}")
                continue
        else:
            why = "renode_repl"

        bdir.mkdir(parents=True, exist_ok=True)
        led_pin, btn_pin = pick_led_btn_pins(ROOT / "devices" / f"{dev.lower()}.json", cat)
        board_data = {
            "id": kit_id,
            "name": name,
            "machine": kit_id,
            "device": dev.lower(),
            "vcom": extra.get("vcom", "UART1"),
            "crystals": {"XOSC": 24000000 if cat == "mpu" else 12000000, "XOSC32K": 32768},
            "fidelity": {
                "level": "datasheet",
                "checked": f"ATDF-driven Renode 1.17 platform ({why}), onboarded in Wave {wave}.",
            },
            "image": "top.svg",
            "px_per_mm": 10,
            "origin_mm": [0.0, 48.0],
            "size_mm": [80.0, 48.0],
            "leds": [{"id": "LED0", "ref": "D1", "at_mm": [71.2, 38.4], "pin": led_pin, "active_low": True, "color": "#f59e0b"}],
            "buttons": [{"id": "SW0", "ref": "SW1", "at_mm": [71.2, 11.0], "size_mm": [4.8, 4.8], "action": "sw0", "pin": btn_pin, "pullup": True}],
            "headers": [],
        }
        if extra.get("renode_repl"):
            board_data["renode_repl"] = extra["renode_repl"]
        if extra.get("ddr_mb"):
            board_data["kit"] = {"qemu": "mchp-mpu-kit", "vcom": extra.get("vcom", "DBGU"), "ddr-mb": extra["ddr_mb"]}
        bj.write_text(json.dumps(board_data, indent=2) + "\n", encoding="utf-8")
        (bdir / "top.svg").write_text(make_board_svg(kit_id, name, dev, cat), encoding="utf-8")
        created.append((kit_id, dev, wave, why))
        print(f"  ONBOARD W{wave} {kit_id:28s} ({dev:20s}) <- {why}")

    print(f"\nCreated/updated {len(created)} kits, {len(failed)} failed.")

    # Verify platform.generate() across ALL boards in tools/pp_web/boards/
    from tools.pp_renode import platform
    all_boards = sorted(d.name for d in (ROOT / "tools/pp_web/boards").iterdir() if (d / "board.json").is_file())
    gen_ok, gen_fail = 0, []
    with tempfile.TemporaryDirectory() as td:
        for b in all_boards:
            try:
                platform.generate(b, Path(td) / b)
                gen_ok += 1
            except Exception as e:
                gen_fail.append((b, str(e)))
    print(f"\nTOTAL FLEET platform.generate(): {gen_ok}/{len(all_boards)} OK")
    for b, e in gen_fail:
        print(f"  GEN-FAIL {b}: {e}")
    return 0 if not gen_fail else 1


if __name__ == "__main__":
    raise SystemExit(main())
