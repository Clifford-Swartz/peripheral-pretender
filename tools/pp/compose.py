# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Wave 2: Composable board + carrier + wing + Click assembly & ATDF pinmux bus router.

Separates compute modules (Curiosity Nano, Xplained Pro, PIM) from carriers,
adapters, Xplained Pro Wings, and mikroBUS Click boards using declarative
connector pin-maps, then resolves every off-chip part down to concrete MCU pads
and validates live firmware PORT/SERCOM pinmux state against `devices/<dev>.json`.

CLI:
  py -m tools.pp.compose list
  py -m tools.pp.compose show --board dm320119 --carrier ev58g97a --click mb1=thermo8
"""

from __future__ import annotations

import argparse
import copy
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .. import store

# ---------------------------------------------------------------------------
# Standard Microchip / mikroBUS connector pin contracts
# ---------------------------------------------------------------------------
CONNECTOR_PINS: dict[str, tuple[str, ...]] = {
    "cnano_header": (
        "I2C_SDA", "I2C_SCL", "SPI_MOSI", "SPI_MISO", "SPI_SCK", "SPI_SS",
        "UART_TX", "UART_RX", "AN0", "AN1", "AN2", "AN3",
        "PWM0", "PWM1", "PWM2", "INT0", "INT1", "INT2",
        "RST0", "RST1", "RST2", "CS0", "CS1", "CS2",
        "GPIO0", "GPIO1", "GPIO2", "GPIO3", "LED0", "SW0",
    ),
    "xpro_ext": (
        "ID", "ADC+", "ADC-", "GPIO1", "GPIO2", "PWM+", "PWM-", "IRQ",
        "SPI_SS_B", "I2C_SDA", "I2C_SCL", "UART_RX", "UART_TX",
        "SPI_SS_A", "SPI_MOSI", "SPI_MISO", "SPI_SCK",
    ),
    "mikrobus": (
        "AN", "RST", "CS", "SCK", "MISO", "MOSI",
        "PWM", "INT", "RX", "TX", "SCL", "SDA",
    ),
    "pim_100": (
        "I2C_SDA", "I2C_SCL", "SPI_MOSI", "SPI_MISO", "SPI_SCK", "EEPROM_CS",
        "UART_TX", "UART_RX", "AN0", "AN1", "PWM0", "PWM1",
        "INT0", "INT1", "RST0", "RST1", "CS0", "CS1",
        "TEMP_AN", "LCD_RS", "LCD_EN", "LCD_RW",
    ),
    "arduino_uno": (
        "D0", "D1", "D2", "D3", "D4", "D5", "D6", "D7",
        "D8", "D9", "D10", "D11", "D12", "D13",
        "A0", "A1", "A2", "A3", "A4", "A5", "SDA", "SCL",
    ),
}

# Standard SERCOM CTRLA pad-role tables (SAM D/C/L/E5x & PIC32CM/CK/CX/CZ)
# DOPO -> {"MOSI": pad_idx, "SCK": pad_idx, "SS": pad_idx}
SERCOM_SPI_DOPO: dict[int, dict[str, int]] = {
    0: {"MOSI": 0, "SCK": 1, "SS": 2},
    1: {"MOSI": 2, "SCK": 3, "SS": 1},
    2: {"MOSI": 3, "SCK": 1, "SS": 2},
    3: {"MOSI": 0, "SCK": 3, "SS": 1},
}
SERCOM_USART_TXPO: dict[int, dict[str, int]] = {
    0: {"TX": 0},
    1: {"TX": 2},
    2: {"TX": 0},
    3: {"TX": 0},
}
SERCOM_I2C_PADS: dict[str, int] = {"SDA": 0, "SCL": 1}

PMUX_LETTER_TO_CODE = {chr(ord("A") + i): i for i in range(16)}
PMUX_CODE_TO_LETTER = {i: chr(ord("A") + i) for i in range(16)}


def to_carrier_mm(u: float, v: float, x: float, y: float, rot: int) -> list[float]:
    """Board mm (y up) -> carrier mm (y up), board rotated rot deg clockwise."""
    du, dv = {0: (u, v), 90: (v, -u), 180: (-u, -v), 270: (-v, u)}[rot % 360]
    return [round(x + du, 3), round(y + dv, 3)]


# ---------------------------------------------------------------------------
# Carrier / Wing / Board loaders (all routed through tools.store)
# ---------------------------------------------------------------------------
def carrier_dirs() -> list[Path]:
    return [root / "catalog" / "carriers" for root in store.roots()
            if (root / "catalog" / "carriers").is_dir()]


def list_carriers() -> dict[str, dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    for folder in carrier_dirs():
        for path in sorted(folder.glob("*.yaml")):
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and "id" in data:
                found.setdefault(data["id"], data)
    return dict(sorted(found.items()))


def load_carrier(carrier_id: str) -> dict[str, Any]:
    cid = carrier_id.strip().lower()
    path = store.find(f"catalog/carriers/{cid}.yaml")
    if path is None:
        avail = ", ".join(list_carriers()) or "(none)"
        raise KeyError(f"Unknown carrier/wing {carrier_id!r}; available: {avail}")
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def load_board_json(board_or_id: str | dict[str, Any]) -> dict[str, Any]:
    if isinstance(board_or_id, dict):
        return copy.deepcopy(board_or_id)
    folder = store.board(board_or_id)
    if folder is None:
        raise KeyError(f"Unknown board {board_or_id!r}")
    return json.loads((folder / "board.json").read_text(encoding="utf-8"))


def _infer_click_bus_and_pins(click_meta: dict[str, Any]) -> tuple[str, int | None, dict[str, str]]:
    """Infer bus type, optional I2C 7-bit address, and mikroBUS logical pin names from clicks.json."""
    bus_str = str(click_meta.get("bus", "")).strip()
    bus_low = bus_str.lower()
    addr: int | None = None
    pins: dict[str, str] = {}

    if "i2c" in bus_low:
        bus = "i2c"
        m = re.search(r"0x([0-9a-fA-F]+)", bus_str)
        if m:
            addr = int(m.group(1), 16)
        pins.update({"SDA": "SDA", "SCL": "SCL"})
    elif "spi" in bus_low:
        bus = "spi"
        pins.update({"MOSI": "MOSI", "MISO": "MISO", "SCK": "SCK", "CS": "CS"})
    elif "uart" in bus_low:
        bus = "uart"
        pins.update({"TX": "TX", "RX": "RX"})
    elif "pwm" in bus_low:
        bus = "pwm"
        pins["PWM"] = "PWM"
    elif "analog" in bus_low or "adc" in bus_low:
        bus = "analog"
        pins["AN"] = "AN"
    else:
        bus = "gpio"

    for sig in click_meta.get("signals", []):
        p = str(sig.get("pin", "")).upper()
        if p in CONNECTOR_PINS["mikrobus"]:
            pins[str(sig.get("id", p)).upper()] = p
    for led in click_meta.get("leds", []):
        p = str(led.get("pin", "")).upper()
        if p in CONNECTOR_PINS["mikrobus"]:
            pins[f"LED_{led.get('id', p)}".upper()] = p
    return bus, addr, pins


# ---------------------------------------------------------------------------
# Board + Carrier + Wing + Click Composition
# ---------------------------------------------------------------------------
@dataclass
class ComposedPart:
    id: str
    name: str
    chip: str
    bus: str
    source: str
    pins: dict[str, str]              # part pin role -> MCU pad (e.g. {"SDA": "PA08", "SCL": "PA09"})
    address: int | None = None
    active_low: bool = False
    unmapped_pins: list[str] = field(default_factory=list)


@dataclass
class ComposedBoard:
    board_json: dict[str, Any]
    connectors: dict[str, dict[str, Any]]  # slot_path -> {"kind", "pin_map": {slot_pin: mcu_pad}, ...}
    parts: list[ComposedPart]
    pullups: set[str]                      # MCU pads with board-level pull-up resistors
    conflicts: list[str]


def _resolve_pin_map(parent_map: dict[str, str], child_map: dict[str, str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for child_pin, parent_pin in child_map.items():
        if parent_pin in parent_map:
            out[child_pin] = parent_map[parent_pin]
    return out


def compose_board(
    board: str | dict[str, Any],
    *,
    host_pin_map: dict[str, str] | None = None,
    carrier: str | dict[str, Any] | None = None,
    attachments: dict[str, str | dict[str, Any]] | None = None,
    clicks: dict[str, str] | None = None,
) -> ComposedBoard:
    """Compose a compute board with an optional carrier, XPRO wings/adapters, and mikroBUS Clicks.

    Parameters
    ----------
    board:
        Board id (via `tools.store`) or raw `board.json` dict.
    host_pin_map:
        Maps logical host socket pins (e.g. `cnano_header` or `xpro_ext` names)
        to concrete MCU pads (e.g. `{"I2C_SDA": "PA08", "I2C_SCL": "PA09", ...}`).
        If omitted, uses `board.json["connector_pins"]` when present.
    carrier:
        Optional carrier id (`ev58g97a`, `ac164162`, `dm240001-2`) or loaded dict.
    attachments:
        Mapping of connector slot name -> wing/adapter id (e.g. `{"ext1": "atoled1-xpro"}`).
    clicks:
        Mapping of mikroBUS slot path -> Click id from `tools/pp_web/clicks.json`
        (e.g. `{"mb1": "thermo8", "ext1.mb1": "oledc"}`).
    """
    b = load_board_json(board)
    pin_map: dict[str, str] = dict(host_pin_map or b.get("connector_pins", {}))

    connectors: dict[str, dict[str, Any]] = {}
    parts: list[ComposedPart] = []
    pullups: set[str] = set()
    conflicts: list[str] = []

    # Seed any connectors already declared directly on the board (e.g. Curiosity Pro EXT1..3 or mikroBUS)
    for cname, cspec in (b.get("connectors") or {}).items():
        connectors[cname] = {
            "kind": cspec["kind"],
            "pin_map": dict(cspec.get("pin_map", {})),
            "source": b.get("id", "board"),
        }

    # 1. Mount compute board onto a carrier if requested
    if carrier is not None:
        car = load_carrier(carrier) if isinstance(carrier, str) else copy.deepcopy(carrier)
        place = (car.get("host_socket") or {}).get("place_mm", [0.0, 0.0, 0])
        px, py, prot = float(place[0]), float(place[1]), int(place[2])

        b["name"] = f"{b.get('name', b.get('id', 'board'))} on {car['name']} ({car['part']})"
        b["carrier"] = car["id"]
        b["size_mm"] = list(car["size_mm"])
        b["origin_mm"] = list(car["origin_mm"])
        if "view_mm" in car:
            b["view_mm"] = copy.deepcopy(car["view_mm"])

        # Transform board LED & button positions into carrier mm coordinates
        for led in b.get("leds", []):
            if "at_mm" in led:
                led["at_mm"] = to_carrier_mm(led["at_mm"][0], led["at_mm"][1], px, py, prot)
        for btn in b.get("buttons", []):
            if "at_mm" in btn:
                btn["at_mm"] = to_carrier_mm(btn["at_mm"][0], btn["at_mm"][1], px, py, prot)

        for pu in car.get("pullups", []):
            if pu in pin_map:
                pullups.add(pin_map[pu])

        headers = list(b.get("headers", []))
        for slot_id, cspec in (car.get("connectors") or {}).items():
            resolved = _resolve_pin_map(pin_map, cspec.get("pin_map", {}))
            connectors[slot_id] = {
                "kind": cspec["kind"],
                "pin_map": resolved,
                "source": car["id"],
                "socket": copy.deepcopy(cspec.get("socket")),
            }
            if cspec["kind"] == "mikrobus":
                hdr: dict[str, Any] = {
                    "id": cspec.get("id", slot_id),
                    "ref": cspec.get("ref", ""),
                    "pins": 16,
                    "slot": slot_id,
                    "mikrobus": {k.lower(): v for k, v in resolved.items()
                                 if k in ("RST", "PWM", "INT", "CS", "AN", "SDA", "SCL", "MOSI", "MISO", "SCK", "TX", "RX")},
                }
                if "INT" in resolved:
                    hdr["int_pin"] = resolved["INT"]
                if cspec.get("socket"):
                    hdr["socket"] = copy.deepcopy(cspec["socket"])
                    hdr["at_mm"] = list(cspec["socket"]["at_mm"])
                headers.append(hdr)
        b["headers"] = headers

        for pspec in car.get("parts", []):
            mapped: dict[str, str] = {}
            unmapped: list[str] = []
            for role, sig in (pspec.get("pins") or {}).items():
                if sig in pin_map:
                    mapped[role] = pin_map[sig]
                else:
                    unmapped.append(f"{role}({sig})")
            parts.append(ComposedPart(
                id=f"{car['id']}.{pspec['id']}",
                name=pspec["name"],
                chip=pspec["chip"],
                bus=pspec["bus"],
                source=car["id"],
                pins=mapped,
                address=pspec.get("address"),
                active_low=bool(pspec.get("active_low", False)),
                unmapped_pins=unmapped,
            ))

    # 2. Attach Xplained Pro Wings / Adapters onto named connector slots
    for slot_id, wing_ref in (attachments or {}).items():
        if slot_id not in connectors:
            raise KeyError(f"Connector slot {slot_id!r} not present on composed board (have: {sorted(connectors)})")
        wing = load_carrier(wing_ref) if isinstance(wing_ref, str) else copy.deepcopy(wing_ref)
        host_kind = (wing.get("host_socket") or {}).get("kind")
        slot_kind = connectors[slot_id]["kind"]
        if host_kind and host_kind != slot_kind:
            raise ValueError(f"Attachment {wing['id']!r} requires {host_kind!r}, but slot {slot_id!r} is {slot_kind!r}")
        slot_pins = connectors[slot_id]["pin_map"]

        for pu in wing.get("pullups", []):
            if pu in slot_pins:
                pullups.add(slot_pins[pu])

        # Propagate any downstream sockets exposed by an adapter (e.g. ATMBUSADAPTER-XPRO -> ext1.mb1)
        for sub_slot, cspec in (wing.get("connectors") or {}).items():
            full_slot = f"{slot_id}.{sub_slot}"
            resolved = _resolve_pin_map(slot_pins, cspec.get("pin_map", {}))
            connectors[full_slot] = {
                "kind": cspec["kind"],
                "pin_map": resolved,
                "source": f"{slot_id}:{wing['id']}",
                "socket": copy.deepcopy(cspec.get("socket")),
            }

        for pspec in wing.get("parts", []):
            mapped = {}
            unmapped = []
            for role, sig in (pspec.get("pins") or {}).items():
                if sig in slot_pins:
                    mapped[role] = slot_pins[sig]
                else:
                    unmapped.append(f"{role}({sig})")
            parts.append(ComposedPart(
                id=f"{slot_id}.{wing['id']}.{pspec['id']}",
                name=pspec["name"],
                chip=pspec["chip"],
                bus=pspec["bus"],
                source=f"{slot_id}:{wing['id']}",
                pins=mapped,
                address=pspec.get("address"),
                active_low=bool(pspec.get("active_low", False)),
                unmapped_pins=unmapped,
            ))

    # 3. Attach mikroBUS Click boards from catalog/clicks_catalog.json + tools/pp_web/clicks.json
    click_catalog: dict[str, Any] = {}
    if clicks:
        extra_clicks_path = store.find("catalog/clicks_catalog.json")
        if extra_clicks_path is not None and extra_clicks_path.is_file():
            raw_cat = json.loads(extra_clicks_path.read_text(encoding="utf-8"))
            if isinstance(raw_cat, dict):
                click_catalog.update(raw_cat.get("clicks", raw_cat))
        click_catalog.update(store.clicks())
    for slot_id, click_id in (clicks or {}).items():
        if slot_id not in connectors:
            raise KeyError(f"mikroBUS slot {slot_id!r} not found (have: {sorted(connectors)})")
        if connectors[slot_id]["kind"] != "mikrobus":
            raise ValueError(f"Slot {slot_id!r} is {connectors[slot_id]['kind']!r}, not 'mikrobus'")
        if click_id not in click_catalog:
            raise KeyError(f"Unknown Click {click_id!r} in clicks catalog")
        cmeta = click_catalog[click_id]
        bus, addr, logical_pins = _infer_click_bus_and_pins(cmeta)
        slot_pins = connectors[slot_id]["pin_map"]
        mapped = {}
        unmapped = []
        for role, mb_pin in logical_pins.items():
            if mb_pin in slot_pins:
                mapped[role] = slot_pins[mb_pin]
            else:
                unmapped.append(f"{role}({mb_pin})")
        parts.append(ComposedPart(
            id=f"{slot_id}.{click_id}",
            name=cmeta.get("name", click_id),
            chip=cmeta.get("chip", click_id),
            bus=bus,
            source=f"{slot_id}:click:{click_id}",
            pins=mapped,
            address=addr,
            unmapped_pins=unmapped,
        ))

    # 4. Detect electrical net conflicts (duplicate I2C addresses on same bus, duplicate SPI CS pads)
    i2c_seen: dict[tuple[str, str, int], str] = {}
    spi_cs_seen: dict[str, str] = {}
    for pt in parts:
        if pt.bus == "i2c" and pt.address is not None and "SDA" in pt.pins and "SCL" in pt.pins:
            key = (pt.pins["SDA"], pt.pins["SCL"], pt.address)
            if key in i2c_seen:
                conflicts.append(
                    f"I2C_ADDR_CONFLICT: {pt.id} and {i2c_seen[key]} both use 0x{pt.address:02X} "
                    f"on SDA={key[0]}/SCL={key[1]}"
                )
            else:
                i2c_seen[key] = pt.id
        if pt.bus == "spi" and "CS" in pt.pins:
            cs_pad = pt.pins["CS"]
            if cs_pad in spi_cs_seen:
                conflicts.append(
                    f"SPI_CS_CONFLICT: {pt.id} and {spi_cs_seen[cs_pad]} share chip-select pad {cs_pad}"
                )
            else:
                spi_cs_seen[cs_pad] = pt.id

    # Embed resolved part summary into composed board_json
    b["composed_parts"] = [
        {
            "id": p.id, "name": p.name, "chip": p.chip, "bus": p.bus,
            "source": p.source, "pins": p.pins,
            **({"address": f"0x{p.address:02X}"} if p.address is not None else {}),
            **({"unmapped_pins": p.unmapped_pins} if p.unmapped_pins else {}),
        }
        for p in parts
    ]
    return ComposedBoard(
        board_json=b,
        connectors=connectors,
        parts=parts,
        pullups=pullups,
        conflicts=conflicts,
    )


# ---------------------------------------------------------------------------
# ATDF Pinmux-Aware Bus Router
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class PadState:
    """Firmware-configured state of one MCU pad (from PORT PINCFG + PMUX)."""
    pmuxen: bool = False
    pmux: str | int = "A"   # Letter 'A'..'P' or integer 0..15
    pullen: bool = False
    dir_out: bool = False

    def pmux_code(self) -> int:
        if isinstance(self.pmux, int):
            return self.pmux
        return PMUX_LETTER_TO_CODE[self.pmux.strip().upper()]


@dataclass(frozen=True)
class SercomState:
    """Firmware-configured state of one SERCOM instance (from CTRLA)."""
    mode: str               # "I2C_MASTER" | "SPI_MASTER" | "USART_INT"
    enable: bool = True
    dopo: int = 0
    dipo: int = 0
    txpo: int = 0
    rxpo: int = 0


@dataclass
class PartRouteResult:
    part_id: str
    chip: str
    bus: str
    connected: bool
    instance: str | None = None
    routed_roles: dict[str, str] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)


class PinmuxRouter:
    """Resolves SERCOM/PORT firmware mux registers against `devices/<device>.json` ATDF signals."""

    def __init__(self, device_json: dict[str, Any]) -> None:
        self.device = device_json.get("device", "unknown")
        # (pad, pmux_code) -> list of (instance, group, index)
        self._by_pad_pmux: dict[tuple[str, int], list[tuple[str, str, int]]] = {}
        # pad -> list of (pmux_code, instance, group, index)
        self._by_pad: dict[str, list[tuple[int, str, str, int]]] = {}
        for sig in device_json.get("signals", []):
            pad = str(sig.get("pad", "")).upper()
            pmux = int(sig.get("pmux", -1))
            if not pad or pmux < 0:
                continue
            inst = str(sig.get("instance", ""))
            grp = str(sig.get("group", ""))
            idx = int(sig.get("index", -1))
            self._by_pad_pmux.setdefault((pad, pmux), []).append((inst, grp, idx))
            self._by_pad.setdefault(pad, []).append((pmux, inst, grp, idx))

    @classmethod
    def for_device(cls, device_name: str) -> PinmuxRouter:
        rel = f"devices/{device_name.strip().lower()}.json"
        path = store.find(rel)
        if path is None:
            raise FileNotFoundError(f"Device JSON not found via store: {rel}")
        return cls(json.loads(path.read_text(encoding="utf-8")))

    def sercom_pad_for(self, pad: str, pmux_code: int) -> tuple[str, int] | None:
        for inst, grp, idx in self._by_pad_pmux.get((pad.upper(), pmux_code), []):
            if inst.startswith("SERCOM") and grp == "PAD" and idx >= 0:
                return inst, idx
        return None

    def available_sercom_muxes(self, pad: str) -> list[tuple[str, str, int]]:
        """Return list of (pmux_letter, sercom_instance, pad_index) supported on @pad."""
        out = []
        for pmux, inst, grp, idx in self._by_pad.get(pad.upper(), []):
            if inst.startswith("SERCOM") and grp == "PAD" and idx >= 0:
                out.append((PMUX_CODE_TO_LETTER.get(pmux, str(pmux)), inst, idx))
        return out

    def active_sercom_roles(
        self,
        port_state: dict[str, PadState],
        sercom_state: dict[str, SercomState],
    ) -> dict[tuple[str, str], list[str]]:
        """Return {(SERCOMn, role): [pads...]} for all pads whose PMUXEN=1 and SERCOM is enabled."""
        active: dict[tuple[str, str], list[str]] = {}
        for pad, pst in port_state.items():
            if not pst.pmuxen:
                continue
            hit = self.sercom_pad_for(pad, pst.pmux_code())
            if hit is None:
                continue
            inst, pad_idx = hit
            sst = sercom_state.get(inst)
            if sst is None or not sst.enable:
                continue
            mode = sst.mode.upper()
            roles: list[str] = []
            if mode == "I2C_MASTER":
                for rname, rpad in SERCOM_I2C_PADS.items():
                    if pad_idx == rpad:
                        roles.append(rname)
            elif mode == "SPI_MASTER":
                dopo_map = SERCOM_SPI_DOPO.get(sst.dopo, {})
                for rname in ("MOSI", "SCK"):
                    if dopo_map.get(rname) == pad_idx:
                        roles.append(rname)
                if sst.dipo == pad_idx:
                    roles.append("MISO")
            elif mode == "USART_INT":
                txpo_map = SERCOM_USART_TXPO.get(sst.txpo, {})
                if txpo_map.get("TX") == pad_idx:
                    roles.append("TX")
                if sst.rxpo == pad_idx:
                    roles.append("RX")
            for role in roles:
                active.setdefault((inst, role), []).append(pad.upper())
        return active

    def check_part(
        self,
        part: ComposedPart,
        port_state: dict[str, PadState],
        sercom_state: dict[str, SercomState],
        board_pullups: set[str] | None = None,
    ) -> PartRouteResult:
        """Verify whether firmware's PORT + SERCOM configuration properly connects @part."""
        pullups = {p.upper() for p in (board_pullups or set())}
        errors: list[str] = []

        if part.bus not in ("i2c", "spi", "uart"):
            return PartRouteResult(part.id, part.chip, part.bus, connected=not part.unmapped_pins,
                                   routed_roles=dict(part.pins),
                                   errors=[f"PIN_UNMAPPED: {u}" for u in part.unmapped_pins])

        req_roles = {
            "i2c": ("SDA", "SCL"),
            "spi": ("MOSI", "SCK"),
            "uart": ("TX", "RX"),
        }[part.bus]
        opt_roles = ("MISO",) if part.bus == "spi" and "MISO" in part.pins else ()
        all_bus_roles = req_roles + opt_roles

        expected_mode = {"i2c": "I2C_MASTER", "spi": "SPI_MASTER", "uart": "USART_INT"}[part.bus]
        active = self.active_sercom_roles(port_state, sercom_state)

        # Check each bus pin's pad configuration
        candidate_instances: set[str] = set()
        routed_roles: dict[str, str] = {}

        for role in all_bus_roles:
            pad = part.pins.get(role)
            if not pad:
                errors.append(f"PIN_UNMAPPED: {part.id}.{role} is not wired to any MCU pad")
                continue
            pad_u = pad.upper()
            pst = port_state.get(pad_u)
            if pst is None or not pst.pmuxen:
                avail = self.available_sercom_muxes(pad_u)
                hint = ", ".join(f"{let}={inst}.PAD[{pi}]" for let, inst, pi in avail[:4]) or "none"
                errors.append(f"PMUXEN_CLEAR: {part.id}.{role} on {pad_u} has PMUXEN=0 (valid muxes: {hint})")
                continue
            hit = self.sercom_pad_for(pad_u, pst.pmux_code())
            if hit is None:
                let = PMUX_CODE_TO_LETTER.get(pst.pmux_code(), str(pst.pmux_code()))
                avail = self.available_sercom_muxes(pad_u)
                hint = ", ".join(f"{l}={i}.PAD[{p}]" for l, i, p in avail[:4]) or "none"
                errors.append(f"WRONG_PMUX: {part.id}.{role} on {pad_u} has PMUX={let} (not a SERCOM pad; valid: {hint})")
                continue
            inst, pad_idx = hit
            sst = sercom_state.get(inst)
            if sst is None or not sst.enable:
                errors.append(f"SERCOM_DISABLED: {inst} (on {pad_u} for {part.id}.{role}) is not enabled")
                continue
            if sst.mode.upper() != expected_mode:
                errors.append(f"WRONG_MODE: {inst} is {sst.mode}, expected {expected_mode} for {part.id}.{role}")
                continue
            if pad_u not in active.get((inst, role), []):
                errors.append(
                    f"ROLE_MISMATCH: {part.id}.{role} is wired to {pad_u} ({inst}.PAD[{pad_idx}]), "
                    f"which is not assigned to role {role} under current CTRLA mux "
                    f"(dopo={sst.dopo}, dipo={sst.dipo}, txpo={sst.txpo}, rxpo={sst.rxpo})"
                )
                continue
            candidate_instances.add(inst)
            routed_roles[role] = pad_u

            # I2C open-drain pull-up check
            if part.bus == "i2c" and pad_u not in pullups and not pst.pullen:
                errors.append(f"MISSING_PULLUP: I2C {role} on {pad_u} has neither board pull-up nor PINCFG.PULLEN=1")

        # SPI chip-select check (must be configured as GPIO output when present)
        if part.bus == "spi" and "CS" in part.pins:
            cs_pad = part.pins["CS"].upper()
            cs_st = port_state.get(cs_pad)
            if cs_st is None or (not cs_st.dir_out and not cs_st.pmuxen):
                errors.append(f"CS_NOT_DRIVEN: SPI CS on {cs_pad} is neither GPIO output (DIR=1) nor hardware SS")
            else:
                routed_roles["CS"] = cs_pad

        if len(candidate_instances) > 1:
            errors.append(f"SPLIT_INSTANCE: {part.id} bus signals span multiple SERCOMs: {sorted(candidate_instances)}")

        inst_out = next(iter(candidate_instances)) if len(candidate_instances) == 1 else None
        return PartRouteResult(
            part_id=part.id,
            chip=part.chip,
            bus=part.bus,
            connected=(len(errors) == 0 and inst_out is not None),
            instance=inst_out,
            routed_roles=routed_roles,
            errors=errors,
        )

    def check_composed_board(
        self,
        composed: ComposedBoard,
        port_state: dict[str, PadState],
        sercom_state: dict[str, SercomState],
    ) -> list[PartRouteResult]:
        return [
            self.check_part(pt, port_state, sercom_state, board_pullups=composed.pullups)
            for pt in composed.parts
        ]


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Peripheral Pretender board/carrier/wing/Click composer")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="List available carriers, adapters, and wings")

    p_show = sub.add_parser("show", help="Compose a board + carrier + attachments + Clicks")
    p_show.add_argument("--board", required=True)
    p_show.add_argument("--carrier", default=None)
    p_show.add_argument("--attach", action="append", default=[], help="slot=wing_id")
    p_show.add_argument("--click", action="append", default=[], help="slot=click_id")
    p_show.add_argument("--pin", action="append", default=[], help="LOGICAL=MCU_PAD (e.g. I2C_SDA=PA08)")

    args = ap.parse_args(argv)
    if args.cmd == "list":
        for cid, data in list_carriers().items():
            print(f"{cid:20s} {data.get('part',''):20s} {data.get('category',''):10s} {data.get('name','')}")
        return 0

    host_pins = dict(item.split("=", 1) for item in args.pin)
    attachments = dict(item.split("=", 1) for item in args.attach)
    clicks = dict(item.split("=", 1) for item in args.click)
    cb = compose_board(args.board, host_pin_map=host_pins, carrier=args.carrier,
                       attachments=attachments, clicks=clicks)
    print(json.dumps({
        "name": cb.board_json.get("name"),
        "connectors": {k: {"kind": v["kind"], "n_pins": len(v["pin_map"])} for k, v in cb.connectors.items()},
        "parts": cb.board_json.get("composed_parts", []),
        "conflicts": cb.conflicts,
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
