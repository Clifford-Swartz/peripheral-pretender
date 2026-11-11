# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Instrument models as data: one YAML file per instrument family.

A model file says what an instrument is and what it can take: how it
identifies itself (*IDN? fields, as regular expressions), which driver
runs it, its capabilities, its channels and their limits (volts, amps,
bandwidth, sample rate), the manual its facts come from, and, for SCPI
instruments, the command table the generic SCPI driver
(drivers/scpi.py) sends. Many instruments then need no Python at all; a
quirky one names a Python driver that reads the same file.

Model files are read from tools/bench/models/ in this checkout and in
each installed pack (tools/store.py), then from the user's directory
(~/.pp/bench/models, $PP_BENCH_HOME/models). The first file with an id
wins. The format is in playbooks/instruments/README.md.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .. import store

SCHEMA = "pp-instrument/1"
MODELS_DIR = "tools/bench/models"


class ModelError(ValueError):
    pass


def user_home() -> Path:
    """The user's bench directory: drivers/ and models/ beside each other."""
    return Path(os.environ.get("PP_BENCH_HOME") or
                Path.home() / ".pp" / "bench")


@dataclass
class Channel:
    id: str
    capability: str
    limits: dict = field(default_factory=dict)  # max_v, max_a, bandwidth_hz...


@dataclass
class InstrumentModel:
    id: str
    name: str
    manufacturer: str
    driver: str
    capabilities: list[str]
    channels: list[Channel]
    idn: dict                       # field -> regex (manufacturer, model)
    manual: list[dict]
    scpi: dict
    variants: dict                  # model number regex -> overrides
    path: Path | None = None
    raw: dict = field(default_factory=dict)

    def channel_ids(self, capability: str) -> list[str]:
        return [c.id for c in self.channels if c.capability == capability]

    def channel(self, capability: str, cid: str) -> Channel | None:
        return next((c for c in self.channels
                     if c.capability == capability and c.id == cid), None)

    def limit(self, capability: str, cid: str, key: str):
        ch = self.channel(capability, cid)
        return ch.limits.get(key) if ch else None

    def limits_json(self) -> dict:
        return {f"{c.capability}:{c.id}": dict(c.limits)
                for c in self.channels}

    def matches(self, idn: dict) -> bool:
        """Does an identification ({"manufacturer", "model", ...}) match?"""
        if not self.idn:
            return False
        return all(re.fullmatch(rx, str(idn.get(k, "")).strip(), re.I)
                   for k, rx in self.idn.items())

    def for_variant(self, model_number: str) -> "InstrumentModel":
        """This family narrowed to one model number: its variant's channel
        limits replace the family defaults. A channel the variant maps to
        null is one this model number does not have (a one-channel member
        of a two-channel family)."""
        for rx, over in self.variants.items():
            if re.fullmatch(rx, model_number.strip(), re.I):
                chans = []
                table = over.get("channels") or {}
                for c in self.channels:
                    key = f"{c.capability}:{c.id}"
                    if key in table and table[key] is None:
                        continue
                    extra = table.get(key) or {}
                    chans.append(Channel(c.id, c.capability,
                                         {**c.limits, **extra}))
                return InstrumentModel(
                    self.id, f"{self.name} ({model_number})",
                    self.manufacturer, self.driver, self.capabilities,
                    chans, self.idn, self.manual, self.scpi, {}, self.path,
                    self.raw)
        return self

    def command(self, key: str) -> str | None:
        return (self.scpi.get("commands") or {}).get(key)


def parse(data: dict, path: Path | None = None) -> InstrumentModel:
    where = str(path) if path else "model"
    if data.get("schema") != SCHEMA:
        raise ModelError(f"{where}: schema must be {SCHEMA!r}")
    for key in ("id", "driver", "capabilities", "channels", "manual"):
        if key not in data:
            raise ModelError(f"{where}: {key!r} missing")
    if not data["manual"]:
        raise ModelError(f"{where}: cite the manual the facts come from")
    chans = []
    for c in data["channels"]:
        c = dict(c)
        cid, cap = str(c.pop("id")), c.pop("capability")
        if cap not in data["capabilities"]:
            raise ModelError(f"{where}: channel {cid} is {cap}, which the "
                             f"model does not list in capabilities")
        chans.append(Channel(cid, cap, c))
    for rx in list(data.get("idn", {}).values()) + list(data.get("variants",
                                                                 {})):
        try:
            re.compile(rx)
        except re.error as e:
            raise ModelError(f"{where}: bad regex {rx!r}: {e}") from None
    return InstrumentModel(
        id=data["id"], name=data.get("name", data["id"]),
        manufacturer=data.get("manufacturer", ""), driver=data["driver"],
        capabilities=list(data["capabilities"]), channels=chans,
        idn=dict(data.get("idn", {})), manual=list(data["manual"]),
        scpi=dict(data.get("scpi", {})), variants=dict(data.get("variants",
                                                                 {})),
        path=path, raw=data)


def load(path: str | Path) -> InstrumentModel:
    path = Path(path)
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as e:
        raise ModelError(f"{path}: {e}") from None
    if not isinstance(data, dict):
        raise ModelError(f"{path}: not a mapping")
    return parse(data, path)


def model_dirs() -> list[Path]:
    """Where model files are looked for, first wins."""
    dirs = [root / MODELS_DIR for root in store.roots()]
    return dirs + [user_home() / "models"]


def models() -> dict[str, InstrumentModel]:
    """Every model file here: id -> model."""
    found: dict[str, InstrumentModel] = {}
    for d in model_dirs():
        for p in sorted(d.glob("*.yaml")):
            m = load(p)
            found.setdefault(m.id, m)
    return found


def find(model_id: str) -> InstrumentModel:
    if Path(model_id).suffix in (".yaml", ".yml") and Path(model_id).is_file():
        return load(model_id)
    try:
        return models()[model_id]
    except KeyError:
        raise ModelError(f"no instrument model {model_id!r}; known: "
                         f"{', '.join(models())}") from None


def match_idn(idn: dict) -> InstrumentModel | None:
    """The model whose idn patterns match, narrowed to the variant."""
    for m in models().values():
        if m.matches(idn):
            return m.for_variant(idn.get("model", ""))
    return None


def parse_idn(text: str) -> dict:
    """A SCPI *IDN? reply: manufacturer, model, serial, firmware."""
    parts = [p.strip() for p in text.strip().split(",")]
    parts += [""] * (4 - len(parts))
    return {"manufacturer": parts[0], "model": parts[1], "serial": parts[2],
            "firmware": ",".join(parts[3:]).strip(",")}
