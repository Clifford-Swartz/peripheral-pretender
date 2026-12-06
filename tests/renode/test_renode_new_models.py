# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Empirical Renode 1.17 verification for the 7 new behavioral C# models:
PP_Mcp2518fd, PP_Atecc608, PP_Pac193x, PP_Enc28j60, PP_Bno055, PP_Mcp4725,
and PP_At30tse758.

Loads all 7 models live on an ev15n46a platform's SERCOM SPI/I2C buses inside
Renode via Host(), exercises both monitor-callable methods/properties and real
SPI/I2C bus transactions, and asserts datasheet-accurate register values.
"""

from __future__ import annotations

import hashlib
import math
import re
import struct
from pathlib import Path

import pytest

from tools.pp_renode.host import MONITOR_ERROR, Host, current
from tools.pp_renode.platform import generate
from tools.pp_renode.run import RenodeNotFound, _monitor_path, find_renode


def _require_renode():
    try:
        return find_renode()
    except RenodeNotFound as exc:
        pytest.skip(str(exc))


def _parse_int(text: str) -> int:
    text = text.strip()
    m = re.search(r"0x[0-9A-Fa-f]+|-?\d+", text)
    assert m, f"expected integer in monitor output: {text!r}"
    tok = m.group(0)
    return int(tok, 16) if tok.lower().startswith("0x") else int(tok)


def _parse_float(text: str) -> float:
    text = text.strip()
    m = re.search(r"-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?", text)
    assert m, f"expected float in monitor output: {text!r}"
    return float(m.group(0))


def _parse_bytes(text: str) -> list[int]:
    """Parse Renode monitor byte[] output like '[0x04, 0x11, 0x33, 0x43]'."""
    vals = re.findall(r"0x[0-9A-Fa-f]+", text)
    return [int(v, 16) for v in vals]


def _fmt_bytes(data: bytes | list[int]) -> str:
    return "[" + ", ".join(f"0x{b:02X}" for b in data) + "]"


def _atecc_crc16(data: bytes) -> int:
    """Microchip ATECC608 CRC-16 (poly 0x8005, LSB-first bit order)."""
    crc = 0x0000
    for b in data:
        for shift in range(8):
            data_bit = (b >> shift) & 1
            crc_bit = (crc >> 15) & 1
            crc = (crc << 1) & 0xFFFF
            if data_bit ^ crc_bit:
                crc ^= 0x8005
    return crc


def _mcp2518_crc16_cms(data: bytes) -> int:
    """MCP2518FD CRC-16/CMS (poly 0x8005, init 0xFFFF, MSB-first)."""
    crc = 0xFFFF
    for b in data:
        crc ^= (b << 8) & 0xFFFF
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x8005) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return crc


EXTRA_REPL = """\
mcp2518fd: Miscellaneous.PP_Mcp2518fd @ sercom1 0

enc28j60: Miscellaneous.PP_Enc28j60 @ sercom1 1

atecc608: Miscellaneous.PP_Atecc608 @ sercom2 0x60

pac193x: Miscellaneous.PP_Pac193x @ sercom2 0x10

bno055: Miscellaneous.PP_Bno055 @ sercom2 0x28

at30tse758: Miscellaneous.PP_At30tse758 @ sercom2 0x4F

mcp4725: Miscellaneous.PP_Mcp4725 @ sercom0 0x60
"""


class RenodeHarness:
    """Drives a live ev15n46a platform with all 7 new models attached."""

    def __init__(self, host: Host, tmp_path: Path):
        self.host = host
        self.tmp_path = tmp_path

    def cmd(self, command: str) -> str:
        out = self.host.execute(command)
        assert MONITOR_ERROR not in out, f"Monitor error on {command!r}:\n{out}"
        return out

    def i2c_write(self, dev: str, data: bytes | list[int]) -> None:
        self.cmd(f"{dev} Write {_fmt_bytes(data)}")

    def i2c_read(self, dev: str, count: int) -> list[int]:
        out = self.cmd(f"{dev} Read {count}")
        data = _parse_bytes(out)
        assert len(data) == count, f"Expected {count} bytes from {dev}, got {data} ({out!r})"
        return data

    def i2c_finish(self, dev: str) -> None:
        self.cmd(f"{dev} FinishTransmission")

    def spi_xfer(self, dev: str, tx_bytes: bytes | list[int], use_pp_iface: bool = False) -> list[int]:
        rx = []
        method = "SpiTransfer" if use_pp_iface else "Transmit"
        for b in tx_bytes:
            out = self.cmd(f"{dev} {method} 0x{b:02X}")
            rx.append(_parse_int(out) & 0xFF)
        self.cmd(f"{dev} FinishTransmission")
        return rx


@pytest.fixture
def env(tmp_path):
    _require_renode()
    h = current()
    owned = h is None
    if owned:
        h = Host()
    plat = generate("ev15n46a", tmp_path)
    extra = tmp_path / "new_models.repl"
    extra.write_text(EXTRA_REPL, encoding="utf-8")
    h.begin(tmp_path / "renode.log")
    try:
        harness = RenodeHarness(h, tmp_path)
        harness.cmd('mach create "ev15n46a"')
        harness.cmd(f"machine LoadPlatformDescription @{_monitor_path(plat.repl)}")
        harness.cmd(f"machine LoadPlatformDescription @{_monitor_path(extra)}")
        for setup_cmd in plat.setup:
            harness.cmd(setup_cmd)
        yield harness
    finally:
        h.end()
        if owned:
            h.close()


# =============================================================================
# 1. PP_Mcp2518fd (CAN FD SPI Controller)
# =============================================================================

def test_mcp2518fd(env: RenodeHarness):
    dev = "sysbus.sercom1.mcp2518fd"

    def read_sfr(addr: int, use_pp: bool = False) -> int:
        cmd_hi = 0x30 | ((addr >> 8) & 0x0F)
        cmd_lo = addr & 0xFF
        rx = env.spi_xfer(dev, [cmd_hi, cmd_lo, 0, 0, 0, 0], use_pp_iface=use_pp)
        return struct.unpack("<I", bytes(rx[2:6]))[0]

    def write_sfr(addr: int, val: int) -> None:
        cmd_hi = 0x20 | ((addr >> 8) & 0x0F)
        cmd_lo = addr & 0xFF
        payload = list(struct.pack("<I", val))
        env.spi_xfer(dev, [cmd_hi, cmd_lo] + payload)

    # Core device SFRs (test both ISPIPeripheral Transmit and IPP_SpiDevice SpiTransfer)
    assert read_sfr(0xE14, use_pp=True) == 0x00000000  # DEVID
    osc = read_sfr(0xE00)
    assert (osc & (1 << 10)) != 0  # OSCRDY
    assert (osc & (1 << 12)) != 0  # SCLKRDY
    assert (osc & (1 << 8)) == 0   # PLLRDY off until PLLEN=1
    write_sfr(0xE00, 0x00000061)   # enable PLLEN (bit 0)
    assert (read_sfr(0xE00) & (1 << 8)) != 0  # PLLRDY set!

    assert read_sfr(0xE04) == 0x00000003  # IOCON
    assert read_sfr(0x004) == 0x003E0F0F  # C1NBTCFG
    assert read_sfr(0x008) == 0x000E0303  # C1DBTCFG
    assert ((read_sfr(0x000) >> 21) & 0x7) == 4  # C1CON.OPMOD == Config (4)
    assert _parse_int(env.cmd(f"{dev} OpMode")) == 4

    # 2 KB RAM (0x400..0xBFF) round-trip
    ram_pattern = [0x12, 0x34, 0x56, 0x78, 0x9A, 0xBC, 0xDE, 0xF0]
    env.spi_xfer(dev, [0x24, 0x00] + ram_pattern)  # Write at 0x400
    rx_ram = env.spi_xfer(dev, [0x34, 0x00] + [0] * 8)
    assert rx_ram[2:] == ram_pattern

    # Read CRC (0xB) on C1NBTCFG (0x004, 4 bytes)
    rx_crc = env.spi_xfer(dev, [0xB0, 0x04, 0x04] + [0] * 6)
    data_bytes = bytes(rx_crc[3:7])
    assert struct.unpack("<I", data_bytes)[0] == 0x003E0F0F
    rx_crc_val = (rx_crc[7] << 8) | rx_crc[8]
    expected_crc = _mcp2518_crc16_cms(bytes([0xB0, 0x04, 0x04]) + data_bytes)
    assert rx_crc_val == expected_crc

    # Write CRC (0xA) valid & invalid CRC on ECCCON (0xE0C)
    ecc_val = struct.pack("<I", 0x00000007)
    hdr = bytes([0xAE, 0x0C, 0x04]) + ecc_val
    crc_ok = _mcp2518_crc16_cms(hdr)
    env.spi_xfer(dev, list(hdr) + [crc_ok >> 8, crc_ok & 0xFF])
    assert read_sfr(0xE0C) == 0x00000007
    assert (read_sfr(0xE08) & (1 << 16)) == 0  # CRCERRIF clear

    # Bad CRC write must be rejected and set CRCERRIF
    bad_val = struct.pack("<I", 0x00000000)
    bad_hdr = bytes([0xAE, 0x0C, 0x04]) + bad_val
    env.spi_xfer(dev, list(bad_hdr) + [0xBA, 0xAD])
    assert read_sfr(0xE0C) == 0x00000007  # unchanged!
    assert (read_sfr(0xE08) & (1 << 16)) != 0  # CRCERRIF set!

    # Write Safe (0xC) single SFR byte at IOCON (0xE04)
    safe_hdr = bytes([0xCE, 0x04, 0xA5])
    safe_crc = _mcp2518_crc16_cms(safe_hdr)
    env.spi_xfer(dev, list(safe_hdr) + [safe_crc >> 8, safe_crc & 0xFF])
    assert (read_sfr(0xE04) & 0xFF) == 0xA5

    # Internal Loopback (OPMOD=2): TX FIFO 1 -> RX FIFO 2
    # Configure FIFO 1 (0x05C): TXEN=1 (bit 7), FSIZE=3 (bits 28:24), PLSIZE=0 (8B), FRESET=1
    write_sfr(0x05C, (3 << 24) | (1 << 10) | (1 << 7))
    # Configure FIFO 2 (0x068): TXEN=0, FSIZE=3, PLSIZE=0, FRESET=1
    write_sfr(0x068, (3 << 24) | (1 << 10))
    # Enter Internal Loopback mode: REQOP=2 (bits 26:24)
    c1con = read_sfr(0x000)
    write_sfr(0x000, (c1con & ~(0x7 << 24)) | (2 << 24))
    assert ((read_sfr(0x000) >> 21) & 0x7) == 2
    assert _parse_int(env.cmd(f"{dev} OpMode")) == 2

    # Write CAN FD TX message object into RAM at 0x400 + C1FIFOUA1 (0x064)
    tx_ua = read_sfr(0x064)
    tx_ram_addr = 0x400 + tx_ua
    t0 = 0x123                  # Standard ID 0x123
    t1 = 8 | (1 << 7)           # DLC=8, FDF=1 (CAN FD)
    msg_payload = bytes([0xDE, 0xAD, 0xBE, 0xEF, 0x11, 0x22, 0x33, 0x44])
    tx_obj = struct.pack("<II", t0, t1) + msg_payload
    env.spi_xfer(dev, [0x20 | ((tx_ram_addr >> 8) & 0x0F), tx_ram_addr & 0xFF] + list(tx_obj))

    # Trigger UINC (bit 8) + TXREQ (bit 9) on C1FIFOCON1 (0x05C)
    write_sfr(0x05C, (3 << 24) | (1 << 9) | (1 << 8) | (1 << 7))
    assert _parse_int(env.cmd(f"{dev} TransmittedFrames")) == 1
    assert _parse_int(env.cmd(f"{dev} ReceivedFrames")) == 1

    # Verify RX FIFO 2 status (C1FIFOSTA2 at 0x06C) has TFNRFNIF (bit 0) = 1 and C1INT.RXIF (bit 1) = 1
    assert (read_sfr(0x06C) & 1) == 1
    assert (read_sfr(0x01C) & (1 << 1)) != 0

    # Read echoed RX message object from 0x400 + C1FIFOUA2 (0x070)
    rx_ua = read_sfr(0x070)
    rx_ram_addr = 0x400 + rx_ua
    rx_raw = env.spi_xfer(dev, [0x30 | ((rx_ram_addr >> 8) & 0x0F), rx_ram_addr & 0xFF] + [0] * 16)
    r0, r1 = struct.unpack("<II", bytes(rx_raw[2:10]))
    assert r0 == t0
    assert r1 == t1
    assert bytes(rx_raw[10:18]) == msg_payload

    # Increment RX FIFO 2 tail (UINC bit 8) -> now empty
    write_sfr(0x068, (3 << 24) | (1 << 8))
    assert (read_sfr(0x06C) & 1) == 0

    # SPI Reset command (0x00, 0x00) returns to Config mode (OPMOD=4)
    env.spi_xfer(dev, [0x00, 0x00])
    assert ((read_sfr(0x000) >> 21) & 0x7) == 4


# =============================================================================
# 2. PP_Atecc608 (CryptoAuthentication I2C)
# =============================================================================

def test_atecc608(env: RenodeHarness):
    dev = "sysbus.sercom2.atecc608"

    def send_cmd(opcode: int, param1: int, param2: int, data: bytes = b"") -> bytes:
        count = 1 + 1 + 1 + 2 + len(data) + 2
        body = bytes([count, opcode, param1, param2 & 0xFF, (param2 >> 8) & 0xFF]) + data
        crc = _atecc_crc16(body)
        pkt = bytes([0x03]) + body + bytes([crc & 0xFF, (crc >> 8) & 0xFF])
        env.i2c_write(dev, pkt)
        env.i2c_finish(dev)
        # First read count byte? Or read full response after knowing length:
        # Read 1 byte to get count? Wait: I2CStart(true) continues reading from txPos,
        # so read first byte then remaining (count - 1) bytes!
        hdr = env.i2c_read(dev, 1)
        resp_len = hdr[0]
        assert 4 <= resp_len <= 128, f"invalid ATECC response length {resp_len}"
        rest = env.i2c_read(dev, resp_len - 1)
        env.i2c_finish(dev)
        full = bytes(hdr + rest)
        rx_crc = full[-2] | (full[-1] << 8)
        assert rx_crc == _atecc_crc16(full[:-2]), f"CRC mismatch on response {full.hex()}"
        return full[1:-2]

    # Verify default address and power-on Wake response [0x04, 0x11, 0x33, 0x43]
    assert _parse_int(env.cmd(f"{dev} I2CAddress")) == 0x60
    wake = env.i2c_read(dev, 4)
    env.i2c_finish(dev)
    assert wake == [0x04, 0x11, 0x33, 0x43]

    # Info (0x30, Revision mode 0x00) -> 0x00, 0x00, 0x60, 0x02 (ATECC608B)
    rev = send_cmd(0x30, 0x00, 0x0000)
    assert rev == bytes([0x00, 0x00, 0x60, 0x02])

    # SelfTest (0x77) -> 0x00
    assert send_cmd(0x77, 0x00, 0x0000) == bytes([0x00])

    # Random (0x1B) -> two distinct 32-byte blocks
    r1 = send_cmd(0x1B, 0x00, 0x0000)
    r2 = send_cmd(0x1B, 0x00, 0x0000)
    assert len(r1) == 32 and len(r2) == 32
    assert r1 != r2 and any(r1)

    # Read (0x02): 4B Config word 0 (SN[0..3]) & 32B Config block 0
    sn0 = send_cmd(0x02, 0x00, 0x0000)
    assert len(sn0) == 4 and sn0[:2] == bytes([0x01, 0x23])
    cfg0 = send_cmd(0x02, 0x80, 0x0000)
    assert len(cfg0) == 32
    assert cfg0[4:8] == bytes([0x00, 0x00, 0x60, 0x02])  # RevNum
    assert cfg0[12] == 0xEE                              # SN[8] constant

    # Write + Read Data zone (zone=2, slot 1, 32B)
    slot_data = bytes(range(0xA0, 0xC0))
    assert send_cmd(0x12, 0x82, 0x0008, slot_data) == bytes([0x00])
    assert send_cmd(0x02, 0x82, 0x0008) == slot_data

    # SHA (0x47): real SHA-256 across Start -> Update (64B) -> End (remainder)
    msg = b"Peripheral Pretender ATECC608B SHA-256 verification payload -- 0123456789ABCDEF!"
    assert len(msg) > 64
    assert send_cmd(0x47, 0x00, 0x0000) == bytes([0x00])               # Start
    assert send_cmd(0x47, 0x01, 64, msg[:64]) == bytes([0x00])         # Update
    digest = send_cmd(0x47, 0x02, len(msg) - 64, msg[64:])             # End
    assert digest == hashlib.sha256(msg).digest()

    # Nonce (0x16): Pass-through (mode 0x03) & Random (mode 0x00)
    assert send_cmd(0x16, 0x03, 0x0000, bytes(range(32))) == bytes([0x00])
    assert env.cmd(f"{dev} TempKeyValid").strip() == "True"
    rand_out = send_cmd(0x16, 0x00, 0x0000, bytes(range(20)))
    assert len(rand_out) == 32

    # Idle (0x02) retains TempKeyValid; Sleep (0x01) clears it and Reset (0x00) returns Wake
    env.i2c_write(dev, [0x02])
    env.i2c_finish(dev)
    assert env.cmd(f"{dev} TempKeyValid").strip() == "True"

    env.i2c_write(dev, [0x01])
    env.i2c_finish(dev)
    assert env.cmd(f"{dev} TempKeyValid").strip() == "False"

    env.i2c_write(dev, [0x00])
    env.i2c_finish(dev)
    assert env.i2c_read(dev, 4) == [0x04, 0x11, 0x33, 0x43]
    env.i2c_finish(dev)

    # Bad CRC command returns 0xFF error status
    env.i2c_write(dev, [0x03, 0x07, 0x30, 0x00, 0x00, 0x00, 0xDE, 0xAD])
    env.i2c_finish(dev)
    err = env.i2c_read(dev, 4)
    env.i2c_finish(dev)
    assert err[0] == 0x04 and err[1] == 0xFF


# =============================================================================
# 3. PP_Pac193x (4-Channel Power/Energy Monitor I2C)
# =============================================================================

def test_pac193x(env: RenodeHarness):
    dev = "sysbus.sercom2.pac193x"

    def read_reg(reg: int, count: int) -> list[int]:
        env.i2c_write(dev, [reg])
        data = env.i2c_read(dev, count)
        env.i2c_finish(dev)
        return data

    # Product / Manufacturer / Revision IDs
    assert _parse_int(env.cmd(f"{dev} I2CAddress")) == 0x10
    assert read_reg(0xFD, 1) == [0x5B]  # PAC1934 PRODUCT_ID
    assert read_reg(0xFE, 1) == [0x5D]  # MANUFACTURER_ID
    assert read_reg(0xFF, 1) == [0x03]  # REVISION_ID

    # Update live channels via monitor: not yet visible until REFRESH
    env.cmd(f"{dev} SetChannel 1 16.0 50.0")
    env.cmd(f"{dev} SetChannel 2 8.0 25.0")
    assert read_reg(0x07, 2) == [0x00, 0x00]  # VBUS1 still 0 before REFRESH

    # Issue REFRESH (0x00)
    env.i2c_write(dev, [0x00])
    env.i2c_finish(dev)

    # Verify latched CH1 (16V = 0x8000, 50mV = 0x8000, VPOWER = 0x40000000)
    assert read_reg(0x07, 2) == [0x80, 0x00]                  # VBUS1
    assert read_reg(0x0B, 2) == [0x80, 0x00]                  # VSENSE1
    assert read_reg(0x0F, 2) == [0x80, 0x00]                  # VBUS1_AVG
    assert read_reg(0x13, 2) == [0x80, 0x00]                  # VSENSE1_AVG
    assert read_reg(0x17, 4) == [0x40, 0x00, 0x00, 0x00]      # VPOWER1
    assert read_reg(0x02, 3) == [0x00, 0x00, 0x01]            # ACC_COUNT = 1
    assert read_reg(0x03, 6) == [0x00, 0x00, 0x04, 0x00, 0x00, 0x00]  # VPOWER1_ACC

    # Verify CH2 (8V = 0x4000, 25mV = 0x4000, VPOWER = 0x10000000)
    assert read_reg(0x08, 2) == [0x40, 0x00]                  # VBUS2
    assert read_reg(0x0C, 2) == [0x40, 0x00]                  # VSENSE2
    assert read_reg(0x18, 4) == [0x10, 0x00, 0x00, 0x00]      # VPOWER2

    # Issue REFRESH_V (0x1F): keeps accumulating without reset
    env.i2c_write(dev, [0x1F])
    env.i2c_finish(dev)
    assert read_reg(0x02, 3) == [0x00, 0x00, 0x02]            # ACC_COUNT = 2
    assert read_reg(0x03, 6) == [0x00, 0x00, 0x08, 0x00, 0x00, 0x00]  # 2x VPOWER1

    # Disable CH2 via CHANNEL_DIS (0x1C = 0x40) + REFRESH_G (0x1E)
    env.i2c_write(dev, [0x1C, 0x40])
    env.i2c_finish(dev)
    env.i2c_write(dev, [0x1E])
    env.i2c_finish(dev)
    assert read_reg(0x08, 2) == [0x00, 0x00]                  # CH2 disabled -> 0
    assert read_reg(0x07, 2) == [0x80, 0x00]                  # CH1 still active
    assert read_reg(0x02, 3) == [0x00, 0x00, 0x01]            # ACC_COUNT reset


# =============================================================================
# 4. PP_Enc28j60 (SPI Ethernet Controller)
# =============================================================================

def test_enc28j60(env: RenodeHarness):
    dev = "sysbus.sercom1.enc28j60"

    def rcr(addr: int, is_mac_mii: bool = False, use_pp: bool = False) -> int:
        if is_mac_mii:
            rx = env.spi_xfer(dev, [addr & 0x1F, 0x00, 0x00], use_pp_iface=use_pp)
            return rx[2]
        rx = env.spi_xfer(dev, [addr & 0x1F, 0x00], use_pp_iface=use_pp)
        return rx[1]

    def wcr(addr: int, val: int) -> None:
        env.spi_xfer(dev, [0x40 | (addr & 0x1F), val])

    def bfs(addr: int, mask: int) -> None:
        env.spi_xfer(dev, [0x80 | (addr & 0x1F), mask])

    def bfc(addr: int, mask: int) -> None:
        env.spi_xfer(dev, [0xA0 | (addr & 0x1F), mask])

    def select_bank(bank: int) -> None:
        bfc(0x1F, 0x03)
        if bank:
            bfs(0x1F, bank & 0x03)

    # Common registers (test both ISPIPeripheral and IPP_SpiDevice)
    assert (rcr(0x1D, use_pp=True) & 0x01) == 1  # ESTAT.CLKRDY == 1
    assert (rcr(0x1E) & 0x80) == 0x80            # ECON2.AUTOINC == 1

    # Switch to Bank 3 -> read EREVID (0x12) = 0x06
    select_bank(3)
    assert rcr(0x12) == 0x06
    assert rcr(0x0A, is_mac_mii=True) == 0x00    # MISTAT.BUSY == 0 (dummy byte!)

    # Switch to Bank 2 -> verify MAC register dummy byte on MAMXFLL/H (0x0A/0x0B = 0x0600)
    select_bank(2)
    assert rcr(0x0A, is_mac_mii=True) == 0x00
    assert rcr(0x0B, is_mac_mii=True) == 0x06

    # MII PHY reads: PHID1 (0x02) = 0x0083, PHID2 (0x03) = 0x1400
    def read_phy_mii(phy_reg: int) -> int:
        select_bank(2)
        wcr(0x14, phy_reg)           # MIREGADR
        wcr(0x12, 0x01)              # MICMD.MIIRD = 1
        select_bank(3)
        assert (rcr(0x0A, is_mac_mii=True) & 0x01) == 0  # MISTAT.BUSY == 0
        select_bank(2)
        wcr(0x12, 0x00)              # clear MIIRD
        lo = rcr(0x18, is_mac_mii=True)  # MIRDL
        hi = rcr(0x19, is_mac_mii=True)  # MIRDH
        return lo | (hi << 8)

    assert read_phy_mii(0x02) == 0x0083  # PHID1
    assert read_phy_mii(0x03) == 0x1400  # PHID2
    assert (read_phy_mii(0x01) & 0x0004) != 0  # PHSTAT1.LLSTAT == 1 (LinkUp)

    # Toggle monitor LinkUp property
    env.cmd(f"{dev} LinkUp false")
    assert (read_phy_mii(0x01) & 0x0004) == 0
    env.cmd(f"{dev} LinkUp true")
    assert (read_phy_mii(0x01) & 0x0004) != 0

    # 8 KB Buffer RAM write/read with AUTOINC=1 via WBM (0x7A) / RBM (0x3A)
    select_bank(0)
    wcr(0x02, 0x00)  # EWRPTL = 0x0200
    wcr(0x03, 0x02)  # EWRPTH
    frame = [0xAA, 0xBB, 0xCC, 0xDD, 0xEE, 0xFF, 0x01, 0x02]
    env.spi_xfer(dev, [0x7A] + frame)
    assert (rcr(0x02) | (rcr(0x03) << 8)) == 0x0208  # EWRPT auto-incremented!

    wcr(0x00, 0x00)  # ERDPTL = 0x0200
    wcr(0x01, 0x02)  # ERDPTH
    rx_buf = env.spi_xfer(dev, [0x3A] + [0] * len(frame))
    assert rx_buf[1:] == frame
    assert (rcr(0x00) | (rcr(0x01) << 8)) == 0x0208  # ERDPT auto-incremented!

    # Soft Reset Command (SRC = 0xFF) restores bank 0 & defaults
    select_bank(3)
    env.spi_xfer(dev, [0xFF])
    assert rcr(0x1F) == 0x00         # ECON1 == 0
    assert (rcr(0x1D) & 0x01) == 1   # ESTAT.CLKRDY == 1


# =============================================================================
# 5. PP_Bno055 (Bosch 9-DOF IMU I2C)
# =============================================================================

def test_bno055(env: RenodeHarness):
    dev = "sysbus.sercom2.bno055"

    def read_regs(reg: int, count: int) -> list[int]:
        env.i2c_write(dev, [reg])
        data = env.i2c_read(dev, count)
        env.i2c_finish(dev)
        return data

    def write_reg(reg: int, val: int) -> None:
        env.i2c_write(dev, [reg, val])
        env.i2c_finish(dev)

    # Burst read IDs on Page 0 (0x00..0x06)
    assert _parse_int(env.cmd(f"{dev} I2CAddress")) == 0x28
    ids = read_regs(0x00, 7)
    assert ids[0] == 0xA0  # CHIP_ID
    assert ids[1] == 0xFB  # ACC_ID
    assert ids[2] == 0x32  # MAG_ID
    assert ids[3] == 0x0F  # GYR_ID
    assert (ids[4] | (ids[5] << 8)) == 0x0311  # SW_REV
    assert read_regs(0x35, 1) == [0xFF]        # CALIB_STAT
    assert read_regs(0x34, 1) == [25]          # TEMP = 25 C

    # Page 0 / Page 1 switching via PAGE_ID (0x07)
    write_reg(0x07, 1)
    assert read_regs(0x07, 1) == [1]
    assert read_regs(0x08, 1) == [0x0D]        # ACC_CONFIG on Page 1
    write_reg(0x08, 0x1F)
    assert read_regs(0x08, 1) == [0x1F]
    write_reg(0x07, 0)
    assert read_regs(0x00, 1) == [0xA0]        # Back on Page 0

    # Set NDOF OPR_MODE (0x3D = 0x0C) and PWR_MODE (0x3E = 0x00)
    write_reg(0x3E, 0x00)
    write_reg(0x3D, 0x0C)
    assert read_regs(0x3D, 1) == [0x0C]

    # Monitor SetEuler & SetAccel -> read EUL_DATA, QUA_DATA, ACC_DATA
    env.cmd(f"{dev} SetEuler 90.0 -15.5 22.25")
    env.cmd(f"{dev} SetAccel 1.5 -2.25 9.81")

    eul_raw = bytes(read_regs(0x1A, 6))
    heading, roll, pitch = struct.unpack("<hhh", eul_raw)
    assert heading == 90 * 16           # 1440
    assert roll == int(-15.5 * 16)      # -248
    assert pitch == int(22.25 * 16)     # 356

    qua_raw = bytes(read_regs(0x20, 8))
    qw, qx, qy, qz = struct.unpack("<hhhh", qua_raw)
    norm = math.sqrt(qw * qw + qx * qx + qy * qy + qz * qz)
    assert abs(norm - 16384.0) < 4.0, f"quaternion not unit length: {(qw, qx, qy, qz)}"

    acc_raw = bytes(read_regs(0x08, 6))
    ax, ay, az = struct.unpack("<hhh", acc_raw)
    assert (ax, ay, az) == (150, -225, 981)

    # SYS_TRIGGER (0x3F) RST_SYS (bit 5 = 0x20) resets OPR_MODE to CONFIGMODE (0x00)
    write_reg(0x3F, 0x20)
    assert read_regs(0x3D, 1) == [0x00]


# =============================================================================
# 6. PP_Mcp4725 (12-bit I2C DAC with EEPROM)
# =============================================================================

def test_mcp4725(env: RenodeHarness):
    dev = "sysbus.sercom0.mcp4725"

    assert _parse_int(env.cmd(f"{dev} I2CAddress")) == 0x60
    assert abs(_parse_float(env.cmd(f"{dev} VrefMillivolts")) - 3300.0) < 1e-6

    # Initial 5-byte status readback: RDY=1 (bit 7)
    st = env.i2c_read(dev, 5)
    env.i2c_finish(dev)
    assert (st[0] & 0x80) != 0
    assert st[1:5] == [0x00, 0x00, 0x00, 0x00]

    # Fast-mode 2-byte write: DAC = 0x800 (mid-scale -> 1650.0 mV)
    env.i2c_write(dev, [0x08, 0x00])
    env.i2c_finish(dev)
    assert abs(_parse_float(env.cmd(f"{dev} OutputMillivolts")) - 1650.0) < 0.01
    rb = env.i2c_read(dev, 5)
    env.i2c_finish(dev)
    assert (rb[0] & 0x80) != 0
    assert rb[1:3] == [0x80, 0x00]  # DAC = 0x800
    assert rb[3:5] == [0x00, 0x00]  # EEPROM untouched

    # Write-DAC 3-byte (0x40): DAC = 0xC00 (3072 -> 2475.0 mV)
    env.i2c_write(dev, [0x40, 0xC0, 0x00])
    env.i2c_finish(dev)
    assert abs(_parse_float(env.cmd(f"{dev} OutputMillivolts")) - 2475.0) < 0.01
    rb = env.i2c_read(dev, 5)
    env.i2c_finish(dev)
    assert rb[1:3] == [0xC0, 0x00]
    assert rb[3:5] == [0x00, 0x00]

    # Write-DAC+EEPROM 3-byte (0x60): DAC = 0x400 (1024 -> 825.0 mV)
    env.i2c_write(dev, [0x60, 0x40, 0x00])
    env.i2c_finish(dev)
    assert abs(_parse_float(env.cmd(f"{dev} OutputMillivolts")) - 825.0) < 0.01
    rb = env.i2c_read(dev, 5)
    env.i2c_finish(dev)
    assert rb[1:3] == [0x40, 0x00]  # DAC = 0x400
    assert rb[3:5] == [0x04, 0x00]  # EEPROM = 0x400

    # Overwrite DAC via IPP_I2CDevice interface, then Reset() reloads EEPROM (0x400)
    env.cmd(f"{dev} I2CStart false")
    env.cmd(f"{dev} I2CSend 0x0F")
    env.cmd(f"{dev} I2CSend 0xFF")
    env.cmd(f"{dev} I2CStop")
    assert _parse_int(env.cmd(f"{dev} DacValue")) == 0xFFF

    env.cmd(f"{dev} Reset")
    assert _parse_int(env.cmd(f"{dev} DacValue")) == 0x400

    # VrefMillivolts property updates OutputMillivolts
    env.cmd(f"{dev} VrefMillivolts 5000")
    assert abs(_parse_float(env.cmd(f"{dev} OutputMillivolts")) - 1250.0) < 0.01


# =============================================================================
# 7. PP_At30tse758 (AT30TSE758A / AT30TS75A I2C Temperature Sensor)
# =============================================================================

def test_at30tse758(env: RenodeHarness):
    dev = "sysbus.sercom2.at30tse758"

    def read_reg16(reg: int) -> int:
        env.i2c_write(dev, [reg])
        b = env.i2c_read(dev, 2)
        env.i2c_finish(dev)
        return (b[0] << 8) | b[1]

    def write_reg16(reg: int, val: int) -> None:
        env.i2c_write(dev, [reg, (val >> 8) & 0xFF, val & 0xFF])
        env.i2c_finish(dev)

    # Defaults: addr 0x4F, CONFIG=0x6000 (12-bit), T_LOW=75C (0x4B00), T_HIGH=80C (0x5000)
    assert _parse_int(env.cmd(f"{dev} I2CAddress")) == 0x4F
    assert read_reg16(0x01) == 0x6000
    assert read_reg16(0x02) == 0x4B00
    assert read_reg16(0x03) == 0x5000

    # Positive 12-bit Q8.4 temperature: 25.0625 C -> 401 << 4 = 0x1910
    env.cmd(f"{dev} TemperatureC 25.0625")
    assert read_reg16(0x00) == 0x1910

    # Negative signed 12-bit Q8.4 temperature: -10.25 C -> (-164 << 4) & 0xFFFF = 0xF5C0
    env.cmd(f"{dev} TemperatureC -10.25")
    assert read_reg16(0x00) == 0xF5C0

    # Write & read back T_LOW (20 C = 0x1400) and T_HIGH (30 C = 0x1E00)
    write_reg16(0x02, 0x1400)
    write_reg16(0x03, 0x1E00)
    assert read_reg16(0x02) == 0x1400
    assert read_reg16(0x03) == 0x1E00

    # Resolution bits R1:R0=00 (9-bit, 0.5 C step) mask fractional bits < 0.5 C
    write_reg16(0x01, 0x0000)
    env.cmd(f"{dev} TemperatureC 25.25")
    assert read_reg16(0x00) == 0x1900  # 25.0 C at 9-bit resolution
