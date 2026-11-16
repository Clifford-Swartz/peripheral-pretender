# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Build the AVR64EA48 hello firmware with XC8; does not flash the board."""

import os
from pathlib import Path
import subprocess


ROOT = Path(__file__).resolve().parent
XC8 = Path(os.environ.get("XC8_ROOT", "C:/Program Files/Microchip/xc8/v2.50"))
DFP = Path(os.environ.get(
    "AVR_DFP_ROOT",
    str(Path.home() / ".mchp_packs/Microchip/AVR-Ex_DFP/2.8.189"),
))


def main():
    build = ROOT / "build"
    compiler = XC8 / "bin/xc8-cc.exe"
    objcopy = XC8 / "bin/avr-objcopy.exe"
    size = XC8 / "avr/bin/avr-size.exe"
    for required in (compiler, objcopy, size, DFP / "xc8"):
        if not required.exists():
            raise FileNotFoundError(required)
    build.mkdir(exist_ok=True)

    subprocess.run([
        str(compiler), "-mcpu=avr64ea48", f"-mdfp={(DFP / 'xc8').as_posix()}",
        "-std=c99", "-O1", "-g", "-Wall", "-Wextra", "-Werror",
        "-Wl,-Map=build/hello.map", "-o", "build/hello.elf", "main.c",
    ], cwd=ROOT, check=True)
    subprocess.run([
        str(objcopy), "-O", "ihex", "-R", ".eeprom", "-R", ".fuse",
        "-R", ".lock", "-R", ".signature", "-R", ".user_signatures",
        "build/hello.elf", "build/hello.hex",
    ], cwd=ROOT, check=True)
    subprocess.run([str(size), "build/hello.elf"], cwd=ROOT, check=True)
    print(f"Firmware: {build / 'hello.hex'}", flush=True)


if __name__ == "__main__":
    main()
