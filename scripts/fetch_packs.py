# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Download and unpack the device packs this project builds against.

The packs land in the layout the MPLAB VS Code extensions use,
<root>/<Vendor>/<Name>/<version>/, so the generator, firmware Makefile and
harness find them without extra configuration.  Root: --packs-dir, else
$PP_PACKS, else ~/.mchp_packs. Windows HTTPS uses the operating-system
certificate verifier supplied by the project requirements; other hosts use
the standard-library verifier.
"""
from __future__ import annotations

import argparse
import io
import os
import ssl
import sys
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

# Pinned to the versions the generator and firmware were verified with.
PACKS = [
    {
        "path": ("Microchip", "PIC32CM-JH_DFP", "1.3.221"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.PIC32CM-JH_DFP.1.3.221.atpack",
        "check": "PIC32CM-JH01/atdf/PIC32CM5164JH01100.atdf",
    },
    {
        "path": ("Microchip", "PIC32CM-MC_DFP", "1.4.67"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.PIC32CM-MC_DFP.1.4.67.atpack",
        "check": "Microchip.PIC32CM-MC_DFP.pdsc",
    },
    {
        # AVR64EA48 (Curiosity Nano EV66E56A): ATDF at atdf/AVR64EA48.atdf
        # (no family subfolder), avr-gcc device specs under gcc/dev/.
        "path": ("Microchip", "AVR-Ex_DFP", "2.8.189"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.AVR-Ex_DFP.2.8.189.atpack",
        "check": "atdf/AVR64EA48.atdf",
    },
    {
        # SAME51J20A (Curiosity CircuitPython board of the PyKit Explorer):
        # ATDF at atdf/ATSAME51J20A.atdf (no family folder).
        "path": ("Microchip", "SAME51_DFP", "3.9.267"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.SAME51_DFP.3.9.267.atpack",
        "check": "atdf/ATSAME51J20A.atdf",
    },
    {
        "path": ("Microchip", "SAMC21_DFP", "3.9.248"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.SAMC21_DFP.3.9.248.atpack",
        "check": "samc21/atdf/ATSAMC21J18A.atdf",
    },
    {
        "path": ("Microchip", "SAME54_DFP", "3.12.283"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.SAME54_DFP.3.12.283.atpack",
        "check": "atdf/ATSAME54P20A.atdf",
    },
    {
        "path": ("Microchip", "PIC32CX-SG41_DFP", "1.6.172"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.PIC32CX-SG41_DFP.1.6.172.atpack",
        "check": "atdf/PIC32CX1025SG41128.atdf",
    },
    {
        "path": ("Microchip", "PIC32CX-SG61_DFP", "1.3.171"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.PIC32CX-SG61_DFP.1.3.171.atpack",
        "check": "atdf/PIC32CX1025SG61128.atdf",
    },
    {
        "path": ("Microchip", "SAML21_DFP", "3.8.229"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.SAML21_DFP.3.8.229.atpack",
        "check": "saml21b/atdf/ATSAML21J18B.atdf",
    },
    {
        "path": ("Microchip", "SAML22_DFP", "3.9.215"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.SAML22_DFP.3.9.215.atpack",
        "check": "atdf/ATSAML22N18A.atdf",
    },
    {
        "path": ("Microchip", "SAMR34_DFP", "2.2.187"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.SAMR34_DFP.2.2.187.atpack",
        "check": "atdf/ATSAMR34J18B.atdf",
    },
    {
        "path": ("Microchip", "WLR089_DFP", "1.1.26"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.WLR089_DFP.1.1.26.atpack",
        "check": "atdf/WLR089U0.atdf",
    },
    {
        # ATmega4809 (Curiosity Nano DM320115)
        "path": ("Microchip", "ATmega_DFP", "3.6.299"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.ATmega_DFP.3.6.299.atpack",
        "check": "atdf/ATmega4809.atdf",
    },
    {
        # tinyAVR 0/1/2 (Curiosity Nanos, Xplained kits)
        "path": ("Microchip", "ATtiny_DFP", "3.4.278"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.ATtiny_DFP.3.4.278.atpack",
        "check": "atdf/ATtiny3217.atdf",
    },
    {
        # AVR DA/DB/DD Curiosity Nanos
        "path": ("Microchip", "AVR-Dx_DFP", "2.8.343"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.AVR-Dx_DFP.2.8.343.atpack",
        "check": "atdf/AVR128DA48.atdf",
    },
    {
        # AVR32SD32 Curiosity Nano
        "path": ("Microchip", "AVR-Sx_DFP", "1.2.26"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.AVR-Sx_DFP.1.2.26.atpack",
        "check": "atdf/AVR32SD32.atdf",
    },
    {
        # AVR32LA32 Curiosity Nano
        "path": ("Microchip", "AVR-Lx_DFP", "1.4.50"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.AVR-Lx_DFP.1.4.50.atpack",
        "check": "atdf/AVR32LA32.atdf",
    },
    {
        "path": ("Microchip", "SAMD21_DFP", "3.8.270"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.SAMD21_DFP.3.8.270.atpack",
        "check": "samd21a/atdf/ATSAMD21J18A.atdf",
    },
    {
        "path": ("Microchip", "SAMD20_DFP", "3.7.231"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.SAMD20_DFP.3.7.231.atpack",
        "check": "samd20/atdf/ATSAMD20J18.atdf",
    },
    {
        "path": ("Microchip", "SAMD11_DFP", "2.7.195"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.SAMD11_DFP.2.7.195.atpack",
        "check": "atdf/ATSAMD11D14AM.atdf",
    },
    {
        "path": ("Microchip", "SAMDA1_DFP", "2.8.196"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.SAMDA1_DFP.2.8.196.atpack",
        "check": "atdf/ATSAMDA1J16B.atdf",
    },
    {
        "path": ("Microchip", "SAMR21_DFP", "2.1.155"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.SAMR21_DFP.2.1.155.atpack",
        "check": "atdf/ATSAMR21G18A.atdf",
    },
    {
        "path": ("Microchip", "SAMHA1_DFP", "2.5.190"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.SAMHA1_DFP.2.5.190.atpack",
        "check": "samha1ab/atdf/ATSAMHA1G17AB.atdf",
    },
    {
        "path": ("Microchip", "PIC32CM-GV_DFP", "1.3.47"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.PIC32CM-GV_DFP.1.3.47.atpack",
        "check": "PIC32CM-GV00/atdf/PIC32CM3204GV00064.atdf",
    },
    {
        "path": ("Microchip", "SAMV71_DFP", "4.13.257"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.SAMV71_DFP.4.13.257.atpack",
        "check": "samv71b/atdf/ATSAMV71Q21B.atdf",
    },
    {
        "path": ("Microchip", "SAME70_DFP", "4.13.292"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.SAME70_DFP.4.13.292.atpack",
        "check": "same70b/atdf/ATSAME70Q21B.atdf",
    },
    {
        "path": ("Microchip", "PIC32CZ-CA70_DFP", "1.4.79"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.PIC32CZ-CA70_DFP.1.4.79.atpack",
        "check": "atdf/PIC32CZ2051CA70144.atdf",
    },
    {
        "path": ("Microchip", "SAMG_DFP", "3.10.223"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.SAMG_DFP.3.10.223.atpack",
        "check": "samg55/atdf/ATSAMG55J19.atdf",
    },
    {
        "path": ("Microchip", "PIC32CK-GC_DFP", "1.5.239"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.PIC32CK-GC_DFP.1.5.239.atpack",
        "check": "PIC32CK-GC01/atdf/PIC32CK2051GC01144.atdf",
    },
    {
        "path": ("Microchip", "PIC32CK-SG_DFP", "1.10.278"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.PIC32CK-SG_DFP.1.10.278.atpack",
        "check": "PIC32CK-SG01/atdf/PIC32CK2051SG01144.atdf",
    },
    {
        "path": ("Microchip", "PIC32CZ-CA80_DFP", "1.7.219"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.PIC32CZ-CA80_DFP.1.7.219.atpack",
        "check": "CA80/atdf/PIC32CZ8110CA80208.atdf",
    },
    {
        "path": ("Microchip", "PIC32CZ-CA90_DFP", "1.8.226"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.PIC32CZ-CA90_DFP.1.8.226.atpack",
        "check": "CA90/atdf/PIC32CZ8110CA90208.atdf",
    },
    {
        "path": ("Microchip", "PIC32CZ-CA91_DFP", "1.4.23"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.PIC32CZ-CA91_DFP.1.4.23.atpack",
        "check": "atdf/PIC32CZ4010CA91208.atdf",
    },
    {
        "path": ("Microchip", "PIC32CX-BZ_DFP", "1.4.243"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.PIC32CX-BZ_DFP.1.4.243.atpack",
        "check": "WBZ451/atdf/WBZ451.atdf",
    },
    {
        "path": ("Microchip", "PIC32CX-BZ3_DFP", "1.4.259"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.PIC32CX-BZ3_DFP.1.4.259.atpack",
        "check": "WBZ35/atdf/WBZ351.atdf",
    },
    {
        # The pack Harmony's csp_apps_pic32cxbz3_wbz3 projects pin
        "path": ("Microchip", "PIC32CX-BZ3_DFP", "1.3.216"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.PIC32CX-BZ3_DFP.1.3.216.atpack",
        "check": "Microchip.PIC32CX-BZ3_DFP.pdsc",
    },
    {
        # The pack Harmony's csp_apps_pic32cxbz6_wmbz6 projects pin
        "path": ("Microchip", "PIC32CX-BZ6_DFP", "1.3.38"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.PIC32CX-BZ6_DFP.1.3.38.atpack",
        "check": "Microchip.PIC32CX-BZ6_DFP.pdsc",
    },
    {
        "path": ("Microchip", "PIC32CX-BZ6_DFP", "1.5.90"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.PIC32CX-BZ6_DFP.1.5.90.atpack",
        "check": "PIC32WM_BZ6204/atdf/PIC32WM_BZ6204.atdf",
    },
    {
        "path": ("Microchip", "SAML10_DFP", "3.12.277"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.SAML10_DFP.3.12.277.atpack",
        "check": "atdf/ATSAML10E16A.atdf",
    },
    {
        "path": ("Microchip", "PIC32CM-LE_DFP", "1.4.336"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.PIC32CM-LE_DFP.1.4.336.atpack",
        "check": "atdf/PIC32CM5164LE00100.atdf",
    },
    {
        "path": ("Microchip", "SAML11_DFP", "4.6.350"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.SAML11_DFP.4.6.350.atpack",
        "check": "atdf/ATSAML11E16A.atdf",
    },
    {
        "path": ("Microchip", "PIC32CM-LS_DFP", "1.4.351"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.PIC32CM-LS_DFP.1.4.351.atpack",
        "check": "PIC32CM-LS00/atdf/PIC32CM5164LS00100.atdf",
    },
    {
        "path": ("Microchip", "PIC32CM-SG00_DFP", "1.2.83"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.PIC32CM-SG00_DFP.1.2.83.atpack",
        "check": "atdf/PIC32CM5112SG00100.atdf",
    },
    {
        "path": ("Microchip", "PIC32CM-GC00_DFP", "1.0.27"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.PIC32CM-GC00_DFP.1.0.27.atpack",
        "check": "atdf/PIC32CM5112GC00100.atdf",
    },
    {
        "path": ("Microchip", "SAM9X7_DFP", "1.14.258"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.SAM9X7_DFP.1.14.258.atpack",
        "check": "atdf/SAM9X75D2G.atdf",
    },
    {
        "path": ("Microchip", "SAMA7D65_DFP", "1.13.139"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.SAMA7D65_DFP.1.13.139.atpack",
        "check": "atdf/SAMA7D65.atdf",
    },
    {
        "path": ("Microchip", "SAMA7G5_DFP", "1.16.352"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.SAMA7G5_DFP.1.16.352.atpack",
        "check": "atdf/SAMA7G54.atdf",
    },
    {
        # PIC32MX470F512H (PIC32MX470 Curiosity, DM320103): MIPS32 M4K
        "path": ("Microchip", "PIC32MX_DFP", "1.7.380"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.PIC32MX_DFP.1.7.380.atpack",
        "check": "atdf/PIC32MX470F512H.atdf",
    },
    {
        # PIC32MM0064GPL036 (PIC32MM Curiosity, DM320101): microAptiv UC
        "path": ("Microchip", "PIC32MM-GPL-0XX_DFP", "1.6.179"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.PIC32MM-GPL-0XX_DFP.1.6.179.atpack",
        "check": "atdf/PIC32MM0064GPL036.atdf",
    },
    {
        # PIC32MK0512MCF100 (PIC32MK MCA Curiosity Pro, EV15D86A)
        "path": ("Microchip", "PIC32MK-MC_DFP", "1.13.270"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.PIC32MK-MC_DFP.1.13.270.atpack",
        "check": "atdf/PIC32MK0512MCF100.atdf",
    },
    {
        # PIC32MZ2064DAR176 (PIC32MZ DA Curiosity, EV87D54A)
        "path": ("Microchip", "PIC32MZ-DA_DFP", "1.7.245"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.PIC32MZ-DA_DFP.1.7.245.atpack",
        "check": "atdf/PIC32MZ2064DAR176.atdf",
    },
    {
        # PIC32MZ1025W104132 (PIC32 WFI32E Curiosity, EV12F11A)
        "path": ("Microchip", "PIC32MZ-W_DFP", "1.12.356"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.PIC32MZ-W_DFP.1.12.356.atpack",
        "check": "atdf/PIC32MZ1025W104132.atdf",
    },
    {
        # Enhanced mid-range PIC16 (PIC16F18446, F15376, F18076, F17146,
        # F15276 Curiosity Nanos): no ATDF, the chips are EDC XML in
        # edc/<device>.PIC; XC8's device support under xc8/pic.
        "path": ("Microchip", "PIC16F1xxxx_DFP", "1.32.471"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.PIC16F1xxxx_DFP.1.32.471.atpack",
        "check": "edc/PIC16F18446.PIC",
    },
    {
        # The packs Microchip's PIC16F18446 Curiosity Nano examples pin
        # (github.com/microchip-pic-avr-examples)
        "path": ("Microchip", "PIC16F1xxxx_DFP", "1.4.119"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.PIC16F1xxxx_DFP.1.4.119.atpack",
        "check": "edc/PIC16F18446.PIC",
    },
    {
        "path": ("Microchip", "PIC16F1xxxx_DFP", "1.2.99"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.PIC16F1xxxx_DFP.1.2.99.atpack",
        "check": "edc/PIC16F18446.PIC",
    },
    {
        # PIC18 Q43/Q40/Q41 (Curiosity Nanos DM164150, EV70C97A, EV26Q64A):
        # the chips are .PIC (EDC) files under edc/, XC8 headers under xc8/.
        "path": ("Microchip", "PIC18F-Q_DFP", "1.31.492"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.PIC18F-Q_DFP.1.31.492.atpack",
        "check": "edc/PIC18F57Q43.PIC",
    },
    {
        # PIC18 K42/K40 (DM182028 Curiosity Nano, DM164136 Curiosity HPC)
        "path": ("Microchip", "PIC18F-K_DFP", "1.17.312"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.PIC18F-K_DFP.1.17.312.atpack",
        "check": "edc/PIC18F47K42.PIC",
    },
    {
        # PIC24FJ256GA705 (DM240016) and PIC24FJ128GA204 (DM240004): no
        # ATDF; the generator reads edc/<device>.PIC, XC16 the xc16/ folder.
        "path": ("Microchip", "PIC24F-GA-GB_DFP", "1.11.479"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.PIC24F-GA-GB_DFP.1.11.479.atpack",
        "check": "edc/PIC24FJ256GA705.PIC",
    },
    {
        "path": ("Microchip", "PIC24F-GP-GU_DFP", "1.2.365"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.PIC24F-GP-GU_DFP.1.2.365.atpack",
        "check": "edc/PIC24FJ64GU205.PIC",
    },
    {
        "path": ("Microchip", "dsPIC33CK-MC_DFP", "1.11.412"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.dsPIC33CK-MC_DFP.1.11.412.atpack",
        "check": "edc/DSPIC33CK64MC105.PIC",
    },
    {
        "path": ("Microchip", "dsPIC33CK-MP_DFP", "1.16.521"),
        "url": "https://packs.download.microchip.com/"
               "Microchip.dsPIC33CK-MP_DFP.1.16.521.atpack",
        "check": "edc/DSPIC33CK256MP508.PIC",
    },
    {
        "path": ("ARM", "CMSIS", "6.1.0"),
        "url": "https://github.com/ARM-software/CMSIS_6/releases/download/"
               "v6.1.0/ARM.CMSIS.6.1.0.pack",
        "check": "CMSIS/Core/Include/core_cm0plus.h",
    },
]


def default_root() -> Path:
    return Path(os.environ.get("PP_PACKS", Path.home() / ".mchp_packs"))


def download_context():
    if os.name == "nt":
        try:
            import truststore
        except ImportError as exc:
            raise SystemExit('Install requirements.txt before downloading packs on Windows') from exc
        return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    return ssl.create_default_context()


def validate_members(archive: zipfile.ZipFile, destination: Path) -> None:
    destination = destination.resolve()
    for member in archive.infolist():
        name = member.filename.replace('\\', '/')
        parts = PurePosixPath(name)
        target = (destination / Path(*parts.parts)).resolve()
        if parts.is_absolute() or '..' in parts.parts or ':' in name or destination not in target.parents:
            raise ValueError('Pack member escapes its destination')


def fetch(pack: dict, root: Path, force: bool) -> Path:
    dest = root.joinpath(*pack["path"])
    if (dest / pack["check"]).is_file() and not force:
        print(f"ok       {dest}")
        return dest
    print(f"download {pack['url']}")
    with urllib.request.urlopen(pack["url"], timeout=120, context=download_context()) as resp:
        data = resp.read()
    dest.mkdir(parents=True, exist_ok=True)
    # Windows: the IAR/Keil folders nest deep enough to pass MAX_PATH, so
    # extract through an extended-length path.
    target = Path("\\\\?\\" + str(dest.resolve())) if os.name == "nt" else dest
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        validate_members(zf, dest)
        zf.extractall(target)
    if not (dest / pack["check"]).is_file():
        raise SystemExit(f"unpacked {dest} but {pack['check']} is missing")
    print(f"unpacked {dest}")
    return dest


def main(argv: list[str] | None = None) -> int:
    import json
    idx_path = Path(__file__).resolve().parents[1] / "tools" / "pp_renode" / "dfp_index.json"
    idx = json.loads(idx_path.read_text(encoding="utf-8")) if idx_path.is_file() else {"packs": {}}
    known_names = sorted({p["path"][1] for p in PACKS} | set((idx.get("packs") or {}).keys()))

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--packs-dir", type=Path, default=default_root(),
                    help="pack root (default: $PP_PACKS or ~/.mchp_packs)")
    ap.add_argument("--force", action="store_true",
                    help="download again even if the pack is present")
    ap.add_argument("--all", action="store_true",
                    help="download all 136 Microchip DFPs + ARM CMSIS (note: individual packs also auto-fetch on first boot)")
    ap.add_argument("--device", action="append", default=[],
                    help="download only the DFP owning this device ID (e.g. dsPIC33AK128MC106)")
    ap.add_argument('--pack', action='append', choices=known_names,
                    help='Download only this pinned pack name; repeat for multiple names')
    args = ap.parse_args(argv)

    pinned_by_name = {p["path"][1]: p for p in PACKS}
    wanted_names: list[str] = []
    if args.device:
        for dev in args.device:
            dl = dev.strip().lower()
            pname = (idx.get("atdf_devices") or {}).get(dl) or (idx.get("edc_devices") or {}).get(dl)
            if not pname:
                raise SystemExit(f"Unknown device {dev!r} in dfp_index.json")
            if pname not in wanted_names:
                wanted_names.append(pname)
    if args.pack:
        for pname in args.pack:
            if pname not in wanted_names:
                wanted_names.append(pname)

    if args.all:
        wanted_names = sorted(set(pinned_by_name) | set((idx.get("packs") or {}).keys()))

    if wanted_names:
        for pname in wanted_names:
            if pname in pinned_by_name:
                fetch(pinned_by_name[pname], args.packs_dir, args.force)
            else:
                meta = idx["packs"][pname]
                dest = args.packs_dir / "Microchip" / pname / meta["version"]
                if dest.is_dir() and any(dest.iterdir()) and not args.force:
                    print(f"ok       {dest}")
                    continue
                print(f"download {meta['url']}")
                with urllib.request.urlopen(meta["url"], timeout=180, context=download_context()) as resp:
                    data = resp.read()
                dest.mkdir(parents=True, exist_ok=True)
                target = Path("\\\\?\\" + str(dest.resolve())) if os.name == "nt" else dest
                with zipfile.ZipFile(io.BytesIO(data)) as zf:
                    validate_members(zf, dest)
                    zf.extractall(target)
                print(f"unpacked {dest}")
        return 0

    for pack in PACKS:
        fetch(pack, args.packs_dir, args.force)
    return 0


if __name__ == "__main__":
    sys.exit(main())
