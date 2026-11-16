# Copyright (c) 2026 Clifford Swartz. MIT License.
"""Validate reviewed board facts and generate the visual and wiring contracts.

python scripts/onboard_board.py board_support/ev76s68a/manifest.json --generate
python scripts/onboard_board.py board_support/ev76s68a/manifest.json --check --sources DIR
No download, simulator build or physical-board access is performed.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import re
import sys
import zipfile
import io
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def compare_devices(current, reference):
    """Describe reuse evidence without promoting shared IP to validated support."""
    instances = lambda d: {i["name"]: {k: i.get(k) for k in
        ("ip_id", "ip_version", "base", "slot_size", "irq", "irqs", "params")}
        for i in d["instances"]}
    a, b = instances(current), instances(reference)
    return {"reference": reference["device"]["name"],
            "same_architecture": current["device"]["architecture"] == reference["device"]["architecture"],
            "same_memory_map": current["memory"] == reference["memory"],
            "same_interrupts": current["interrupts"] == reference["interrupts"],
            "same_ip_versions": {k: (v["ip_id"], v["ip_version"]) for k, v in a.items()} ==
                                {k: (v["ip_id"], v["ip_version"]) for k, v in b.items()},
            "signature": current["core"]["dsu_did_signature"],
            "reference_signature": reference["core"]["dsu_did_signature"],
            "instance_differences": {k: {"current": a.get(k), "reference": b.get(k)}
                                     for k in sorted(a.keys() | b.keys()) if a.get(k) != b.get(k)},
            "pads_removed": sorted({s["pad"] for s in reference["signals"]} -
                                   {s["pad"] for s in current["signals"]}),
            "evidence_limit": "Register/IP compatibility comparison, not silicon validation"}


def preflight(m, root=ROOT):
    if m.get("schema") != "pp-board/1":
        raise ValueError("unsupported board manifest schema")
    for field in ("id", "firmware_board", "device", "machine"):
        if not re.fullmatch(r"[a-z0-9_-]+", m[field]):
            raise ValueError(f"invalid {field}")
    d = json.loads((root / "devices" / (m["device"] + ".json")).read_text(encoding="utf-8"))
    if d["device"]["name"].lower() != m["device"]:
        raise ValueError("exact MCU does not match device descriptor")
    if not (root / "profiles" / (m["device"] + ".yaml")).is_file():
        raise ValueError("exact MCU profile missing; related family is insufficient")
    if m["cpu"].upper() != d["device"]["architecture"]:
        raise ValueError("CPU architecture mismatch")
    if (d["source"]["dfp"], d["source"]["dfp_version"]) != (m["dfp"]["name"], m["dfp"]["version"]):
        raise ValueError("DFP version mismatch")
    if not any(v["ordercode"] == m["ordercode"] and v["package"] == m["package"] for v in d["device"]["variants"]):
        raise ValueError("ordercode/package not present in exact MCU descriptor")
    pads = {s["pad"] for s in d["signals"]}
    for pin in [m["led"]["pin"], m["button"]["pin"], *[p[0] for h in m["pin_headers"] for p in h["pins"] if p[0] and p[0].startswith("P")]]:
        if pin not in pads:
            raise ValueError(f"unknown MCU pin: {pin}")
    uart = m["uart"]
    for pin, index in ((uart["tx"], 0), (uart["rx"], uart["rxpo"])):
        if not any(s["pad"] == pin and s["instance"] == uart["instance"] and s["group"] == "PAD" and s["index"] == index and s["function"] == uart["mux"] for s in d["signals"]):
            raise ValueError(f"UART pin mux does not match ATDF signals: {pin}")
    instance = next(i for i in d["instances"] if i["name"] == uart["instance"])
    # The console uses the UART DRE interrupt (line 0 on SAME51).
    irqs = instance.get("irqs", [instance.get("irq")])
    if not any(i and i["line"] == uart["irq"] for i in irqs):
        raise ValueError("console IRQ does not match device descriptor")
    for source in m["sources"]:
        if not source["url"].startswith("https://") or not re.fullmatch(r"[0-9a-f]{64}", source["sha256"]):
            raise ValueError("each source needs an HTTPS URL and SHA-256")
    report = {"exact_device": d["device"]["name"], "cpu": m["cpu"], "package": m["package"],
            "dfp": m["dfp"], "reuse": "exact existing MCU profile",
            "instances": [{"name": i["name"], "ip": i["ip"],
                           "ip_id": i.get("ip_id"), "ip_version": i.get("ip_version"),
                           "overlay": d["ips"][i["ip"]].get("overlay")} for i in d["instances"]],
            "evidence_limit": "IP overlay presence is not a functional validation result",
            "hardware_compared": m["support"]["hardware_compared"],
            "known_gaps": m["support"]["not_validated"]}
    if m.get("compare_to"):
        reference = json.loads((root / "devices" / (m["compare_to"] + ".json")).read_text(encoding="utf-8"))
        report["related_device_comparison"] = compare_devices(d, reference)
    return report


def outputs(m, root=ROOT):
    is_mc = m["device"] == "pic32cm1216mc00032" and m["uart"]["instance"] == "SERCOM1"
    if not is_mc and (m["device"] != "atsame51j20a" or m["uart"]["instance"] != "SERCOM5"):
        raise ValueError("No generation template for this device/UART yet; extend the template explicitly")
    led, sw, uart = m["led"], m["button"], m["uart"]
    group = lambda pin: ord(pin[1]) - ord("A")
    number = lambda pin: int(pin[2:])
    banner = "Generated by scripts/onboard_board.py; edit the manifest, not this file."
    qemu = f"""/* {banner}
 * AI-assisted, not for upstream QEMU. SPDX-License-Identifier: GPL-2.0-or-later
 */
#ifndef SAME51_CNANO_FACTS_H
#define SAME51_CNANO_FACTS_H
#define NANO_XOSC_HZ {m['clocks']['xosc_hz']}
#define NANO_XOSC32K_HZ {m['clocks']['xosc32k_hz']}
#define NANO_LED0_PIN MCHP_PORT_PIN('{led['pin'][1]}', {number(led['pin'])})
#define NANO_SW0_PIN MCHP_PORT_PIN('{sw['pin'][1]}', {number(sw['pin'])})
#define NANO_VCOM_SERCOM {uart['instance'][6:]}
#endif
"""
    qemu = qemu.replace("SAME51_CNANO", m["firmware_board"].upper())
    firmware = f"""/* {banner} Copyright (c) 2026 Clifford Swartz. MIT License. */
#ifndef BOARD_H
#define BOARD_H
#include "same51j20a.h"
#define BOARD_BANNER "ATSAME51J20A on SAM E51 Curiosity Nano (EV76S68A, rev 3)"
#define BOARD_DID_EXPECTED "(expected 0x61810x04)"
#define VCOM_PORT_GROUP (&PORT_REGS->GROUP[{group(uart['tx'])}])
#define VCOM_TX_PIN {number(uart['tx'])}
#define VCOM_RX_PIN {number(uart['rx'])}
#define VCOM_PMUX_INDEX {number(uart['tx'])//2}
#define VCOM_TX_MUX MUX_{uart['tx']}{uart['mux']}_{uart['instance']}_PAD0
#define VCOM_RX_MUX MUX_{uart['rx']}{uart['mux']}_{uart['instance']}_PAD{uart['rxpo']}
#define VCOM_MCLK_MASK MCLK_APBDMASK_{uart['instance']}_Msk
#define VCOM_GCLK_CORE {uart['instance']}_GCLK_ID_CORE
#define VCOM_USART (&{uart['instance']}_REGS->USART_INT)
#define VCOM_IRQn {uart['instance']}_0_IRQn
#define VCOM_Handler {uart['instance']}_0_Handler
#define VCOM_HANDLER_NAME "{uart['instance']}_0_Handler"
#define VCOM_IRQ_LABEL "irq{uart['irq']}"
#define LED0_GROUP (&PORT_REGS->GROUP[{group(led['pin'])}])
#define LED0_MASK PORT_{led['pin']}
#define LED0_ACTIVE_HIGH {int(not led['active_low'])}
#define SW0_GROUP (&PORT_REGS->GROUP[{group(sw['pin'])}])
#define SW0_PIN {number(sw['pin'])}U
#define BOARD_SERIAL_ADDRS {{0x008061FCU,0x00806010U,0x00806014U,0x00806018U}}
#define BOARD_CALROW_ADDR SW0_ADDR
#define CPU_CLOCK_HZ 120000000U
#endif
"""
    if is_mc:
        firmware = f"""/* {banner} Copyright (c) 2026 Clifford Swartz. MIT License. */
#ifndef BOARD_H
#define BOARD_H
#include "pic32cm1216mc00032.h"
#define BOARD_BANNER "PIC32CM1216MC00032 on PIC32CM MC00 Curiosity Nano (EV10N93A, rev 2)"
#define BOARD_DID_EXPECTED "(expected 0x11070x00)"
#define VCOM_PORT_GROUP (&PORT_REGS->GROUP[0])
#define VCOM_TX_PIN {number(uart['tx'])}
#define VCOM_RX_PIN {number(uart['rx'])}
#define VCOM_PMUX_INDEX {number(uart['tx'])//2}
#define VCOM_TX_MUX MUX_{uart['tx']}{uart['mux']}_{uart['instance']}_PAD0
#define VCOM_RX_MUX MUX_{uart['rx']}{uart['mux']}_{uart['instance']}_PAD1
#define VCOM_USART (&{uart['instance']}_REGS->USART_INT)
#define VCOM_IRQn {uart['instance']}_IRQn
#define VCOM_Handler {uart['instance']}_Handler
#define VCOM_HANDLER_NAME "{uart['instance']}_Handler"
#define VCOM_IRQ_LABEL "irq{uart['irq']}"
#define LED0_GROUP (&PORT_REGS->GROUP[0])
#define LED0_MASK (1U << {number(led['pin'])})
#define SW0_GROUP (&PORT_REGS->GROUP[0])
#define SW0_PIN {number(sw['pin'])}U
#define CPU_CLOCK_HZ 48000000U
#define TEST_PIN_GROUP (&PORT_REGS->GROUP[0])
#define TEST_PIN 16U
#define TEST_EXTINT 0U
#endif
"""
    board = {"id": m["id"], "name": m["name"], "machine": m["machine"], "device": m["device"],
             "generated_by": banner, "manifest": f"board_support/{m['id']}/manifest.json",
             "source": m.get("source_summary", "Microchip DS70005432B; PCBA rev 3 schematic, Gerbers and pick/place. See manifest for pinned sources."),
             "image": "top.svg", "px_per_mm": 20, "origin_mm": m["origin_mm"], "size_mm": m["size_mm"],
             "demo_elf": f"firmware/hello/build/{m['firmware_board']}/blinky.elf",
             "vcom": f"{uart['instance']} ({uart['tx']} TX / {uart['rx']} RX), nEDBG UART transport",
             "leds": [{"id": "LED0", "color": "#ffc400", **led}],
             "buttons": [{"id": "SW0", "action": "sw0", "size_mm": [6.4,6.2], **sw}],
             "headers": [], "pin_headers": m["pin_headers"], "support": m["support"]}
    board["kit"] = {"qemu": "mchp-kit", "vcom": int(uart["instance"][6:])}
    board["crystals"] = {key: value for key, value in {
        "XOSC": m["clocks"]["xosc_hz"],
        "XOSC32K": m["clocks"]["xosc32k_hz"]}.items() if value}
    board["fidelity"] = {"level": "datasheet", "checked":
        "Exact package and board wiring reviewed; not compared with this physical kit. "
        "Shared peripheral implementations do not validate every mode on this device."}
    if m.get("power"):          # the bench layer's rails and limits (tools/bench)
        board["power"] = m["power"]
    make =(f"# {banner}\nDEVICE := pic32cm1216mc00032\n"
            f"DFP_DIR := {m['dfp']['name']}/{m['dfp']['version']}/PIC32CM1216MC00032\n"
            f"VCOM_IRQ := {uart['irq']}\nVCOM_HANDLER := {uart['instance']}_Handler\n") if is_mc else None
    result = {root / "board_support" / m["id"] / "generated" / (m["firmware_board"] + "_facts.h"): qemu,
            root / "firmware/hello/boards" / m["firmware_board"] / "board.h": firmware,
            root / "firmware/hello/boards" / m["firmware_board"] / "board.mk":
                f"# {banner}\nDEVICE := same51j20a\nDFP_DIR := {m['dfp']['name']}/{m['dfp']['version']}\nARCH := -mcpu={m['cpu']} -mthumb -mfloat-abi=soft\nCMSIS_CORE := core_cm4.h\nVCOM_IRQ := {uart['irq']}\nVCOM_HANDLER := {uart['instance']}_0_Handler\n",
            root / "tools/pp_web/boards" / m["id"] / "board.json": json.dumps(board, indent=2) + "\n"}
    if is_mc:
        result[root / "firmware/hello/boards" / m["firmware_board"] / "board.mk"] = make
    return result


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("manifest", type=Path)
    ap.add_argument("--generate", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--report", type=Path)
    ap.add_argument("--validate-runtime", action="store_true", help="require all acceptance ELFs and run hello with zero backlog")
    ap.add_argument("--qemu-out", type=Path, help="explicit QEMU checkout to copy generated board facts into")
    ap.add_argument("--sources", type=Path, help="verify user-guide.pdf and design.zip against pinned source hashes")
    args = ap.parse_args(argv)
    try:
        m = json.loads(args.manifest.read_text(encoding="utf-8"))
        report = preflight(m)
        if args.sources:
            for source in m["sources"]:
                file = args.sources / ("user-guide.pdf" if source["id"] == "user-guide" else "design.zip")
                if hashlib.sha256(file.read_bytes()).hexdigest() != source["sha256"]:
                    raise ValueError(f"source hash mismatch: {file.name}")
            design = zipfile.ZipFile(args.sources / "design.zip")
            gerbers = zipfile.ZipFile(io.BytesIO(design.read(next(n for n in design.namelist() if "Gerbers" in n and n.lower().endswith(".zip")))))
            placement = gerbers.read(next(n for n in gerbers.namelist() if n.startswith("Pick Place"))).decode("utf-8-sig", errors="replace")
            rows = {line.split()[0]: line.split() for line in placement.splitlines() if len(line.split()) > 6}
            for item in [m["led"], m["button"]]:
                position = [float(v) for v in rows[item["ref"]][4:6]]
                if position != item["at_mm"]:
                    raise ValueError(f"pick/place mismatch: {item['ref']}")
            report["source_hashes_verified"] = True
            report["placement_verified"] = True
        generated = outputs(m)
        if args.qemu_out:
            source = next(text for p, text in generated.items() if p.suffix == ".h" and "generated" in p.parts)
            generated[args.qemu_out / "include/hw/arm" / (m["firmware_board"] + "_facts.h")] = source
        for path, text in generated.items():
            if args.generate:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8", newline="\n")
            if args.check and (not path.is_file() or path.read_text(encoding="utf-8") != text):
                raise ValueError(f"stale generated output: {path.relative_to(ROOT) if path.is_relative_to(ROOT) else path}")
        if args.validate_runtime:
            sys.path.insert(0, str(ROOT))
            from tools.pp.runner import RunOptions, run
            build = ROOT / "firmware/hello/build" / m["firmware_board"]
            for app in ("hello", "blinky", "uart_echo"):
                if not (build / (app + ".elf")).is_file():
                    raise ValueError(f"required acceptance firmware missing: {app}.elf")
            result = run(RunOptions(build / "hello.elf", machine=m["machine"]))
            if result.exit_code != 0 or result.unimplemented_summary.get("total", 0):
                raise ValueError("hello firmware failed or accessed unimplemented hardware")
            report["hello_uart"] = result.uart
            report["hello_exit"] = result.exit_code
            report["backlog_total"] = result.unimplemented_summary.get("total", 0)
        if args.report:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(f"{m['kit']}: exact {report['exact_device']} profile checked; pin mux, IRQ, package and DFP checks passed")
        print("Known gaps: " + "; ".join(report["known_gaps"]))
        return 0
    except (ValueError, KeyError, OSError, StopIteration, RuntimeError) as error:
        print(f"Board preflight failed: {error}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
