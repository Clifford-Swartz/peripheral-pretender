# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The Renode platform of an AVR8X board (AVRxt core: AVR Ex): the
counterpart of pp-qemu's hw/avr/avr8x_soc.c, called by platform.generate()
for an AVR8X device. The CPU is PP_AvrCpu over tlib's AVR core
(translate-avr-le.so, playbooks/renode-cores.md).

What it holds, as pp-qemu's SoC does:
- the CPU, its core by flash size (avrxt, avrxt128 above 64 KB, avrxt8k at
  8 KB or less), SP from the end of SRAM;
- flash at 0 (code space), erased to ones; the data space at 0x800000:
  SRAM, the EEPROM (erased; writes need NVMCTRL, not modelled), and the
  32 KB window on the flash that NVMCTRL.CTRLB.FLMAP selects;
- each instance with registers as its model (AVR_BEHAVIOUR, by module) or
  a plain PP_RegBlock (writes logged: the backlog), at its data address,
  its vectors on the CPU's inputs (input n is vector n);
- PORT and VPORT as one PP_Avr8xPort, the "port" (pads, the bench's State
  and Drive);
- Configuration Change Protection: the registers the profile lists
  (profiles/<device>.yaml "ccp", from the data sheet), guarded in their
  models against writes outside the CPU's CCP window.

Only the devices in AVR_DEVICES are generated: the others (AVR Dx, Lx, Sx,
tinyAVR) have models pp-qemu has and Renode not yet (TCA, ADC, TWI, SPI,
RTC) and stay QEMU's.
"""

from __future__ import annotations

import json
from pathlib import Path

import yaml

from tools import store

# The devices whose kit runs on Renode (the AVR64EA48 Curiosity Nano)
AVR_DEVICES = {"avr64ea48"}

MODELS_FILES = ["PP_AvrCpu.cs", "PP_RegBlock.cs", "PP_Avr8x.cs"]

# Models by module (pp-qemu's avr8x_models[]); the rest are PP_RegBlock
AVR_BEHAVIOUR = {
    "BOD": "PP_Avr8xStored", "GPR": "PP_Avr8xStored",
    "PORTMUX": "PP_Avr8xStored", "SLPCTRL": "PP_Avr8xStored",
    "VREF": "PP_Avr8xStored",
    "BOOTROW": "PP_Avr8xNvmBytes", "FUSE": "PP_Avr8xNvmBytes",
    "LOCK": "PP_Avr8xNvmBytes", "LOCKBIT": "PP_Avr8xNvmBytes",
    "SIGROW": "PP_Avr8xNvmBytes", "SYSCFG": "PP_Avr8xNvmBytes",
    "USERROW": "PP_Avr8xNvmBytes",
    "CLKCTRL": "PP_Avr8xClkctrl", "CPUINT": "PP_Avr8xCpuint",
    "NVMCTRL": "PP_Avr8xNvmctrl", "RSTCTRL": "PP_Avr8xRstctrl",
    "WDT": "PP_Avr8xWdt", "USART": "PP_Avr8xUsart", "TCB": "PP_Avr8xTcb",
}
# Vectors (sysbus IRQs 0..n-1) a model raises, as avr8x_connect_vectors()
LINES = {"PP_Avr8xUsart": 3}
CCP_KEYS = {"IOREG": 1, "SPM": 2}
OFFSET_DATA = 0x800000


def is_avr8x(dev: dict) -> bool:
    return dev["device"]["architecture"] == "AVR8X"


def _hex(v: int) -> str:
    return f"0x{v:X}"


def cpu_type(flash_size: int) -> str:
    if flash_size > 64 * 1024:
        return "avrxt128"
    if flash_size <= 8 * 1024:
        return "avrxt8k"
    return "avrxt"


def memory(dev: dict, name: str, space: str) -> dict | None:
    return next((m for m in dev["memory"] if m["name"] == name and
                 m["address_space"] == space), None)


def console(board: dict) -> str | None:
    """The USART of the board's virtual COM port ("USART1 (PC0/PC1), ...")."""
    first = board.get("vcom", "").split(" ")[0]
    return first.lower() if first.startswith("USART") else None


def ccp_guards(device: str, dev: dict) -> dict[str, list[tuple[int, int, int]]]:
    """Instance name -> (offset, protected bits, key) of its registers under
    Configuration Change Protection: the profile's "ccp" (from the data
    sheet), resolved as generator/mchpgen/avrgen.py _ccp_regs() does."""
    prof = store.find(f"profiles/{device}.yaml")
    if prof is None:
        return {}
    spec = yaml.safe_load(prof.read_text(encoding="utf-8")).get("ccp") or {}
    out: dict[str, dict[tuple[int, int], int]] = {}
    for key, regs in spec.items():
        for entry in regs:
            module, reg, *fld = entry.split(".")
            for inst in (i for i in dev["instances"] if i["module"] == module):
                ip = dev["ips"][inst["ip"]]
                r = next(r for v in ip["views"] for r in v["registers"]
                         if r["name"] == reg)
                mask = (1 << 8 * r["size"]) - 1
                if fld:
                    mask = next(f["mask"] for f in r["fields"] if f["name"] == fld[0])
                for n in range(r["size"]):
                    byte = (mask >> 8 * n) & 0xFF
                    if byte:
                        k = (r["offset"] + n, CCP_KEYS[key])
                        out.setdefault(inst["name"], {})[k] = \
                            out.get(inst["name"], {}).get(k, 0) | byte
    return {name: sorted((o, m, k) for (o, k), m in regs.items())
            for name, regs in out.items()}


def nvm_image(inst: dict, dev: dict, revision: int) -> bytes | None:
    """The reset contents of an NVM-backed block (avr8x_nvm_image())."""
    size = inst["slot_size"]
    buf = bytearray(size)
    image = True
    if inst["module"] == "SIGROW":
        buf[:3] = bytes(dev["core"]["signature"])
    elif inst["module"] == "SYSCFG":
        buf[1] = revision                       # REVID
    elif inst["module"] == "USERROW":
        buf[:] = b"\xff" * size
    else:
        image = False                           # FUSE, LOCK: ATDF reset values
    for row in dev.get("data_rows", []):
        lo, hi = row["addr"], row["addr"] + len(row["bytes"])
        if lo < inst["base"] + size and hi > inst["base"]:
            image = True
            for n, b in enumerate(row["bytes"]):
                if inst["base"] <= lo + n < inst["base"] + size:
                    buf[lo + n - inst["base"]] = b
    return bytes(buf) if image else None


def generate(board_id: str, board: dict, dev: dict, out: Path, models_dir: Path,
             regblock_table, revision: int | None = None):
    """(repl lines, setup commands, models, tables, console, port) for
    @board on @dev, as sam.generate() gives them."""
    device = board["device"]
    if device.lower() not in AVR_DEVICES:
        raise ValueError(f"{board_id}: the AVR8X models on Renode cover "
                         f"{', '.join(sorted(AVR_DEVICES))} only")
    flash = memory(dev, "PROGMEM", "prog")
    sram = memory(dev, "INTERNAL_SRAM", "data")
    eeprom = memory(dev, "EEPROM", "data")
    window = memory(dev, "MAPPED_PROGMEM", "data")
    if revision is None:
        revision = next(iter(dev["core"].get("revisions", {}).values()), 0)
    guards = ccp_guards(device, dev)
    lines = [f"// Generated by tools/pp_renode/avr.py for {board_id} ({device}). "
             "Regenerated, never edited.", "",
             "cpu: CPU.PP_AvrCpu @ sysbus",
             f'    cpuType: "{cpu_type(flash["size"])}"',
             f"    initSp: {_hex(sram['base'] + sram['size'] - 1)}", "",
             "flash: Memory.MappedMemory @ sysbus 0x0",
             f"    size: {_hex(flash['size'])}", "",
             f"sram: Memory.MappedMemory @ sysbus {_hex(OFFSET_DATA + sram['base'])}",
             f"    size: {_hex(-(-sram['size'] // 0x400) * 0x400)}", ""]
    setup = [f"sysbus.flash SetRange 0 {_hex(flash['size'])} 0xFF"]
    if eeprom:
        # Renode maps whole 1 KiB pages; nothing else is in the EEPROM's
        lines += [f"eeprom: Memory.MappedMemory @ sysbus {_hex(OFFSET_DATA + eeprom['base'])}",
                  f"    size: {_hex(-(-eeprom['size'] // 0x400) * 0x400)}", ""]
        setup += [f"sysbus.eeprom SetRange 0 {_hex(eeprom['size'])} 0xFF"]
    if window:
        lines += [f"flashmap: Miscellaneous.PP_Avr8xFlashMap @ sysbus "
                  f"{_hex(OFFSET_DATA + window['base'])}",
                  f"    size: {_hex(window['size'])}",
                  f"    flashSize: {_hex(flash['size'])}", ""]
    (out / "regs").mkdir(exist_ok=True)
    tables, port_groups = [], []
    for inst in dev["instances"]:
        if inst["module"] in ("PORT", "VPORT"):
            if inst["module"] == "PORT":
                port_groups.append(inst)
            continue
        ip = dev["ips"].get(inst["ip"])
        if not ip or not inst.get("slot_size") or inst["module"] == "CPU":
            continue
        name = inst["name"].lower()
        model = AVR_BEHAVIOUR.get(inst["module"], "PP_RegBlock")
        guard = guards.get(inst["name"], [])
        table = out / "regs" / f"{name}.txt"
        table.write_text(regblock_table(inst, ip, lambda a: 0xFF, stopgap=False),
                         encoding="utf-8")
        tables.append(table)
        lines += [f"{name}: Miscellaneous.{model} @ sysbus "
                  f"{_hex(OFFSET_DATA + inst['base'])}",
                  f'    table: "{table.as_posix()}"',
                  f"    size: {_hex(inst['slot_size'])}"]
        if model != "PP_RegBlock" and guard:
            lines.append('    ccp: "' + ",".join(f"{o}:{_hex(m)}:{k}" for o, m, k in guard) + '"')
        if model == "PP_Avr8xNvmBytes":
            image = nvm_image(inst, dev, revision)
            if image is not None:
                lines.append(f'    image: "{image.hex().upper()}"')
        vectors = inst.get("vectors") or []
        n = LINES.get(model, 1)
        if vectors and n > 1:
            lines.append(f"    [0-{n - 1}] -> cpu@[{vectors[0]}-{vectors[n - 1]}]")
        elif vectors:
            lines.append(f"    IRQ -> cpu@{vectors[0]}")
        lines.append("")
    port = ""
    if port_groups:
        port = "port"
        base = min(i["base"] for i in port_groups)
        vecs = [(i["vectors"] or [-1])[0] for i in sorted(port_groups, key=lambda i: i["base"])]
        lines += [f"port: GPIOPort.PP_Avr8xPort @ sysbus {_hex(OFFSET_DATA + base)}",
                  f"    groups: {len(port_groups)}"]
        for g, v in enumerate(vecs):
            if v >= 0:
                lines.append(f"    {g} -> cpu@{v}")
        lines.append("")
        vport = next((i for i in dev["instances"] if i["module"] == "VPORT"), None)
        if vport:
            nv = sum(1 for i in dev["instances"] if i["module"] == "VPORT")
            lines += [f"vport: GPIOPort.PP_Avr8xVport @ sysbus {_hex(OFFSET_DATA + vport['base'])}",
                      f"    groups: {nv}", ""]
    models = [models_dir / f for f in MODELS_FILES]
    return lines, setup, models, tables, console(board), port

