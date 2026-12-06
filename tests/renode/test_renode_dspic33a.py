# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Live MIT Renode 1.17 verification of the native dsPIC33A (33Axxx) tlib CPU
core (`translate-dspic33a-le.so`), `PP_Dspic33aCpu.cs`, and `dspic33a.py`.

Tests:
1. Platform generation across dsPIC33AK* and PIC32AK* ATDFs (0x800000 and
   0xC00000 reset families, plus all installed 33Axxx ATDFs).
2. Live Renode 1.17 loading of `dsPIC33AK128MC106`, `PIC32AK1216GC41064`, and
   `dsPIC33AK512MC510`, verifying ATDF SFR reset values on sysbus.
3. Real C program compiled with Microchip `xc-dsc-gcc -mcpu=33AK128MC106 -O1`
   (CRT0 startup, `__data_init_extended` with `repeat.w`, arithmetic, loops,
   recursion, 8/16/32-bit loads/stores, shifts, multiplies, bit ops, signed &
   unsigned compares with `movif`, RAM and SFR writes), executed live in
   Renode 1.17 with exact register and RAM assertions.
4. Real `-O0` C program exercising `lnk`/`ulnk` and `[w14+off]` stack frames.
5. Interrupt vector dispatch via `OnGPIO` / IVT + `retfie` return.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from tools.pp_renode import atdf_cache, dspic33a
from tools.pp_renode.run import RenodeNotFound, _monitor_path, find_renode, own_config

ROOT = Path(__file__).resolve().parents[2]
MODELS_DIR = ROOT / "tools" / "pp_renode" / "models"
XC_DSC_BIN = Path(r"C:\Program Files\Microchip\xc-dsc\v3.10\bin")
XC_DSC_GCC = XC_DSC_BIN / "xc-dsc-gcc.exe"
XC_DSC_OBJDUMP = XC_DSC_BIN / "xc-dsc-objdump.exe"


def _dspic33a_renode() -> Path:
    try:
        renode = find_renode()
    except RenodeNotFound as exc:
        pytest.skip(str(exc))
    if not list(renode.parent.glob("platform-lib/*/translate-dspic33a-le.so")):
        pytest.skip(f"{renode} has no dsPIC33A core (platform-lib/*/translate-dspic33a-le.so)")
    return renode


def _dspic33ak_dfp() -> tuple[Path, Path]:
    if not XC_DSC_GCC.is_file():
        pytest.skip(f"xc-dsc-gcc not installed at {XC_DSC_GCC}")
    packs = Path.home() / ".mchp_packs" / "Microchip" / "dsPIC33AK-MC_DFP"
    xc16_dirs = sorted(packs.glob("*/xc16"), reverse=True)
    if not xc16_dirs:
        pytest.skip(f"dsPIC33AK-MC_DFP not installed under {packs}")
    dfp = xc16_dirs[0]
    gld = dfp / "support" / "dsPIC33A" / "gld" / "p33AK128MC106.gld"
    if not gld.is_file():
        pytest.skip(f"linker script missing: {gld}")
    return dfp, gld


def _run_renode_script(renode: Path, workdir: Path, cmds: list[str], timeout: int = 30) -> str:
    resc = workdir / "run.resc"
    resc.write_text("\n".join(["logLevel 3"] + cmds + ["quit"]) + "\n", encoding="utf-8")
    args = [
        str(renode),
        "--disable-gui",
        "--plain",
        "--console",
        *own_config(workdir),
        "-e",
        f"i @{_monitor_path(resc)}",
    ]
    res = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    assert res.returncode == 0, f"Renode exited {res.returncode}\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"
    assert "[ERROR]" not in res.stdout, f"Renode logged [ERROR]:\n{res.stdout}"
    return res.stdout


def _stage_models(workdir: Path) -> Path:
    mdir = workdir / "models"
    mdir.mkdir(parents=True, exist_ok=True)
    for fname in dspic33a.MODELS_FILES:
        shutil.copy2(MODELS_DIR / fname, mdir / fname)
    return mdir


def _extract_hex_values(stdout: str) -> list[int]:
    vals: list[int] = []
    for line in stdout.splitlines():
        s = line.strip()
        if re.fullmatch(r"0x[0-9A-Fa-f]+", s):
            vals.append(int(s, 16))
    return vals


def test_dspic33a_platform_generation_samples_and_all_atdfs():
    """Verify dspic33a.py generates valid .repl + PP_RegBlock tables for
    dsPIC33AK128MC106, PIC32AK1216GC41064, dsPIC33AK512MC510, and every
    installed 33Axxx ATDF."""
    with tempfile.TemporaryDirectory(prefix="pp-33a-gen-") as td:
        base = Path(td)
        for dev_name, expected_reset in (
            ("dsPIC33AK128MC106", "0x800000"),
            ("PIC32AK1216GC41064", "0x800000"),
            ("dsPIC33AK512MC510", "0xC00000"),
        ):
            if atdf_cache.find_atdf(dev_name) is None:
                pytest.skip(f"ATDF for {dev_name} not installed")
            plat = dspic33a.generate_device_platform(dev_name, base / dev_name)
            repl = plat["repl"].read_text(encoding="utf-8")
            assert 'cpu: CPU.PP_Dspic33aCpu @ sysbus' in repl
            assert 'cpuType: "dspic33a"' in repl
            assert f"resetPc: {expected_reset}" in repl
            assert "flash: Memory.MappedMemory @ sysbus" in repl
            assert "ram: Memory.MappedMemory @ sysbus 0x4000" in repl
            assert "sfr: Miscellaneous.PP_RegBlock @ sysbus 0x40" in repl
            assert len(plat["tables"]) >= 1
            sfr_txt = plat["tables"][0].read_text(encoding="utf-8")
            assert "INTCON1" in sfr_txt and "IVTBASE" in sfr_txt

        # Verify all installed 33Axxx ATDFs generate cleanly
        packs = Path.home() / ".mchp_packs" / "Microchip"
        all_33a = sorted(p for p in packs.rglob("*.atdf") if any(k in str(p) for k in ("33AK", "32AK")))
        assert len(all_33a) >= 60, f"expected ~69 33Axxx ATDFs, found {len(all_33a)}"
        for atdf in all_33a:
            plat = dspic33a.generate_device_platform(atdf.stem, base / "all" / atdf.stem)
            assert plat["repl"].is_file()
            assert len(plat["tables"]) >= 1


@pytest.mark.parametrize("device_name,expected_reset,expected_ivtbase", [
    ("dsPIC33AK128MC106", 0x800000, 0x800000),
    ("PIC32AK1216GC41064", 0x800000, 0x800000),
    ("dsPIC33AK512MC510", 0xC00000, 0x800000),  # ATDF IVTBASE initval is 0x800000
])
def test_dspic33a_sample_platforms_load_live_in_renode(device_name, expected_reset, expected_ivtbase):
    """Load generated dsPIC33AK & PIC32AK platforms live in MIT Renode 1.17 and
    verify CPU reset PC and ATDF SFR reset values."""
    renode = _dspic33a_renode()
    if atdf_cache.find_atdf(device_name) is None:
        pytest.skip(f"ATDF for {device_name} not installed")

    with tempfile.TemporaryDirectory(prefix="pp-33a-load-") as td:
        work = Path(td)
        mdir = _stage_models(work)
        plat = dspic33a.generate_device_platform(device_name, work / "plat", models_dir=mdir)
        cmds = [
            f"include @{_monitor_path(mdir / 'PP_RegBlock.cs')}",
            f"include @{_monitor_path(mdir / 'PP_Dspic33aCpu.cs')}",
            "mach create",
            f"machine LoadPlatformDescription @{_monitor_path(plat['repl'])}",
            *plat["setup"],
            "cpu PC",
            "sysbus ReadDoubleWord 0x70",   # INTCON1 reset = 0x8000
            "sysbus ReadDoubleWord 0x88",   # IVTBASE reset = 0x800000 or 0xC00000
        ]
        out = _run_renode_script(renode, work, cmds)
        vals = _extract_hex_values(out)
        assert vals[-3:] == [expected_reset, 0x8000, expected_ivtbase], f"unexpected values {vals} from:\n{out}"


def test_dspic33a_real_c_execution_in_renode():
    """Compile a real C program with xc-dsc-gcc -mcpu=33AK128MC106 -O1, inspect
    its objdump disassembly, execute it live in Renode 1.17 from __reset
    through crt0 + main(), and assert exact W0..W15, RAM, and SFR results."""
    renode = _dspic33a_renode()
    dfp, gld = _dspic33ak_dfp()

    c_src = r"""
#include <xc.h>
#include <stdint.h>

volatile uint32_t g_res[8];
volatile uint16_t g_u16[2];
volatile uint8_t  g_u8[2];
static uint32_t g_init_data[4] = { 0x11223344u, 0x55667788u, 0xAABBCCDDu, 0x13579BDFu };

__attribute__((noinline))
int32_t fib(int32_t n) {
    if (n <= 1) return n;
    return fib(n - 1) + fib(n - 2);
}

__attribute__((noinline))
uint32_t loop_sum(uint32_t n) {
    uint32_t s = 0;
    for (uint32_t i = 1; i <= n; i++) {
        s += i * 3u;
    }
    return s;
}

__attribute__((noinline))
int32_t signed_cmp(int32_t a, int32_t b) {
    int32_t r = 0;
    if (a < b)  r |= 1;
    if (a <= b) r |= 2;
    if (a > b)  r |= 4;
    if (a >= b) r |= 8;
    if ((uint32_t)a < (uint32_t)b) r |= 16;
    if ((uint32_t)a >= (uint32_t)b) r |= 32;
    return r;
}

__attribute__((noinline))
uint32_t widths_test(void) {
    g_u8[0] = 0xFE;
    g_u8[1] = 0x12;
    g_u16[0] = 0xFFFE;
    g_u16[1] = 0x1234;
    int8_t sb = (int8_t)g_u8[0];
    int16_t sh = (int16_t)g_u16[0];
    return (uint32_t)(sb + sh + (int32_t)g_u8[1] + (int32_t)g_u16[1]);
}

__attribute__((noinline))
uint32_t shift_mul_test(uint32_t a, int32_t b, uint32_t s) {
    uint32_t x = (a << s) ^ (a >> s) ^ (uint32_t)(b >> s);
    return x + (a * (uint32_t)b);
}

int main(void) {
    g_res[0] = (uint32_t)fib(10);
    g_res[1] = loop_sum(10);
    g_res[2] = (uint32_t)signed_cmp(-5, 3);
    g_res[3] = widths_test();
    g_res[4] = shift_mul_test(0x12345678u, -17, 4);
    g_res[5] = g_init_data[0] ^ g_init_data[3];
    /* Write a real device SFR via <xc.h> (CRC CRCDAT at 0x2D0) */
    CRCDAT = 0xCAFEBABEu;
    g_res[6] = CRCDAT;
    g_res[7] = g_res[0] + g_res[1];
    return (int)g_res[7];
}
"""
    with tempfile.TemporaryDirectory(prefix="pp-33a-c-") as td:
        work = Path(td)
        src = work / "prog.c"
        elf = work / "prog.elf"
        src.write_text(c_src, encoding="ascii")

        subprocess.run(
            [str(XC_DSC_GCC), "-mcpu=33AK128MC106", f"-mdfp={dfp}", "-O1",
             str(src), "-o", str(elf), f"-Wl,--script={gld}"],
            check=True,
        )
        dis = subprocess.run(
            [str(XC_DSC_OBJDUMP), f"-mdfp={dfp}", "-d", "-j", ".text", str(elf)],
            capture_output=True, text=True, check=True,
        ).stdout
        assert "<_main>:" in dis and "rcall" in dis and "mulss.l" in dis

        # Resolve g_res symbol address directly from ELF symbol table
        syms = subprocess.run(
            [str(XC_DSC_OBJDUMP), f"-mdfp={dfp}", "-t", str(elf)],
            capture_output=True, text=True, check=True,
        ).stdout
        m = re.search(r"([0-9a-fA-F]{8})\s+.*?\s+_g_res$", syms, re.MULTILINE)
        assert m, f"_g_res symbol not found in ELF:\n{syms[:1000]}"
        g_res_addr = int(m.group(1), 16)

        mdir = _stage_models(work)
        plat = dspic33a.generate_device_platform("dsPIC33AK128MC106", work / "plat", models_dir=mdir)
        load_cmds = dspic33a.load_commands(elf, work / "plat", _monitor_path)

        cmds = [
            f"include @{_monitor_path(mdir / 'PP_RegBlock.cs')}",
            f"include @{_monitor_path(mdir / 'PP_Dspic33aCpu.cs')}",
            "mach create",
            f"machine LoadPlatformDescription @{_monitor_path(plat['repl'])}",
            *plat["setup"],
            *load_cmds,
            'emulation RunFor "0.005"',
            "cpu W0",
            "cpu W15",
            "sysbus ReadDoubleWord 0x2D0",
            *[f"sysbus ReadDoubleWord 0x{g_res_addr + 4 * i:X}" for i in range(8)],
        ]
        out = _run_renode_script(renode, work, cmds)
        vals = _extract_hex_values(out)
        assert len(vals) >= 11, f"unexpected monitor output:\n{out}"
        w0, w15, sfr_crcdat, *g_res = vals[-11:]

        expected_shift_mul = (
            (((0x12345678 << 4) & 0xFFFFFFFF) ^ (0x12345678 >> 4) ^ ((-17 >> 4) & 0xFFFFFFFF))
            + ((0x12345678 * (-17 & 0xFFFFFFFF)) & 0xFFFFFFFF)
        ) & 0xFFFFFFFF
        expected = [
            55,                         # fib(10)
            165,                        # loop_sum(10) = 3 * 55
            35,                         # signed_cmp(-5, 3) = 1 | 2 | 32
            0x1242,                     # widths_test = -2 + -2 + 0x12 + 0x1234
            expected_shift_mul,         # 0xA8201F21
            0x11223344 ^ 0x13579BDF,    # 0x0275A89B (.data initialized by crt0)
            0xCAFEBABE,                 # SFR round-trip
            220,                        # 55 + 165
        ]
        assert g_res == expected, f"RAM mismatch: got {[hex(x) for x in g_res]} != {[hex(x) for x in expected]}"
        assert w0 == 220, f"W0 return value mismatch: {hex(w0)}"
        assert sfr_crcdat == 0xCAFEBABE, f"SFR 0x2D0 mismatch: {hex(sfr_crcdat)}"
        assert w15 >= 0x4020 and (w15 & 3) == 0, f"Stack pointer W15 invalid: {hex(w15)}"


def test_dspic33a_o0_lnk_ulnk_stack_frame_in_renode():
    """Compile a -O0 C function that uses LNK / ULNK and [W14+off] frame
    accesses and verify live execution in Renode 1.17."""
    renode = _dspic33a_renode()
    dfp, gld = _dspic33ak_dfp()

    c_src = r"""
#include <stdint.h>
volatile int32_t g_answer;
int32_t calc_frame(int32_t a, int32_t b) {
    volatile int32_t x = a + b;
    volatile int32_t y = a - b;
    return x * y;
}
int main(void) {
    g_answer = calc_frame(19, 7);
    return (int)g_answer;
}
"""
    with tempfile.TemporaryDirectory(prefix="pp-33a-o0-") as td:
        work = Path(td)
        src = work / "frame.c"
        elf = work / "frame.elf"
        src.write_text(c_src, encoding="ascii")

        subprocess.run(
            [str(XC_DSC_GCC), "-mcpu=33AK128MC106", f"-mdfp={dfp}", "-O0",
             str(src), "-o", str(elf), f"-Wl,--script={gld}"],
            check=True,
        )
        dis = subprocess.run(
            [str(XC_DSC_OBJDUMP), f"-mdfp={dfp}", "-d", "-j", ".text", str(elf)],
            capture_output=True, text=True, check=True,
        ).stdout
        assert "lnk" in dis and "ulnk" in dis

        mdir = _stage_models(work)
        plat = dspic33a.generate_device_platform("dsPIC33AK128MC106", work / "plat", models_dir=mdir)
        load_cmds = dspic33a.load_commands(elf, work / "plat", _monitor_path)
        cmds = [
            f"include @{_monitor_path(mdir / 'PP_RegBlock.cs')}",
            f"include @{_monitor_path(mdir / 'PP_Dspic33aCpu.cs')}",
            "mach create",
            f"machine LoadPlatformDescription @{_monitor_path(plat['repl'])}",
            *plat["setup"],
            *load_cmds,
            'emulation RunFor "0.002"',
            "cpu W0",
        ]
        out = _run_renode_script(renode, work, cmds)
        vals = _extract_hex_values(out)
        # (19 + 7) * (19 - 7) = 26 * 12 = 312 = 0x138
        assert vals[-1] == 312, f"expected 312 (0x138), got {vals} from:\n{out}"


def test_dspic33a_interrupt_vector_and_retfie_in_renode():
    """Verify OnGPIO vector line triggers IVT dispatch, executes a real
    xc-dsc-gcc-assembled ISR, and returns cleanly via RETFIE."""
    renode = _dspic33a_renode()
    dfp, gld = _dspic33ak_dfp()

    asm_src = r"""
.text
.global _main
_main:
    mov.sl #0x4100, w1
    mov.l #0, w0
    mov.l w0, [w1]
    pwrsav #1
    mov.l [w1], w0
    return

.global _my_isr
_my_isr:
    mov.sl #0x4100, w2
    mov.l [w2], w3
    add.l w3, #0x17, w3
    mov.l w3, [w2]
    retfie
"""
    with tempfile.TemporaryDirectory(prefix="pp-33a-irq-") as td:
        work = Path(td)
        src = work / "irq.s"
        elf = work / "irq.elf"
        src.write_text(asm_src, encoding="ascii")

        subprocess.run(
            [str(XC_DSC_GCC), "-mcpu=33AK128MC106", f"-mdfp={dfp}",
             str(src), "-o", str(elf), f"-Wl,--script={gld}"],
            check=True,
        )
        syms = subprocess.run(
            [str(XC_DSC_OBJDUMP), f"-mdfp={dfp}", "-t", str(elf)],
            capture_output=True, text=True, check=True,
        ).stdout
        m = re.search(r"([0-9a-fA-F]{8})\s+.*?\s+_my_isr$", syms, re.MULTILINE)
        assert m, f"_my_isr symbol not found"
        isr_addr = int(m.group(1), 16)

        mdir = _stage_models(work)
        plat = dspic33a.generate_device_platform("dsPIC33AK128MC106", work / "plat", models_dir=mdir)
        load_cmds = dspic33a.load_commands(elf, work / "plat", _monitor_path)
        # Vector 5 IVT entry sits at IVTBASE + 4 + 4*5 = 0x800018
        ivt_entry = 0x800000 + 4 + 4 * 5
        cmds = [
            f"include @{_monitor_path(mdir / 'PP_RegBlock.cs')}",
            f"include @{_monitor_path(mdir / 'PP_Dspic33aCpu.cs')}",
            "mach create",
            f"machine LoadPlatformDescription @{_monitor_path(plat['repl'])}",
            *plat["setup"],
            *load_cmds,
            f"sysbus WriteDoubleWord 0x{ivt_entry:X} 0x{isr_addr:X}",
            'emulation RunFor "0.001"',
            "cpu OnGPIO 5 true",
            'emulation RunFor "0.001"',
            "cpu W0",
            "sysbus ReadDoubleWord 0x4100",
        ]
        out = _run_renode_script(renode, work, cmds)
        vals = _extract_hex_values(out)
        assert vals[-2:] == [0x17, 0x17], f"ISR result mismatch: {vals} from:\n{out}"
