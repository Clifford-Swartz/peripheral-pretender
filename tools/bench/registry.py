# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Drivers as plugins: where they come from, and finding instruments.

A driver is an Instrument subclass with a `driver` name. They come from
three places, the first with a name wins:

1. built in (BUILTIN below);
2. installed Python packages, through the entry point group
   `peripheral_pretender.bench_drivers` (name = the driver's name, value
   = "package.module:Class");
3. the user's directory, ~/.pp/bench/drivers/*.py ($PP_BENCH_HOME moves
   it): every Instrument subclass with a `driver` name in those files.

Model files (tools/bench/model.py) name the driver they run on, so a
SCPI instrument usually needs only a model file.

Discovery asks each kind of connection what is there: VISA resources
answer *IDN?, which picks a model file (and so a driver) by its idn
patterns; Saleae Logic 2 lists its devices; sigrok-cli scans.
"""

from __future__ import annotations

import importlib
import importlib.util
import inspect
import sys
from dataclasses import dataclass
from importlib.metadata import entry_points

from . import model as models
from .audit import AuditLog
from .capabilities import Instrument, InstrumentError

ENTRY_POINT_GROUP = "peripheral_pretender.bench_drivers"

BUILTIN = {
    "scpi": "tools.bench.drivers.scpi:ScpiInstrument",
    "rigol-ds1000z": "tools.bench.drivers.rigol_ds1000z:RigolDs1000z",
    "keysight-infiniivision":
        "tools.bench.drivers.keysight_infiniivision:KeysightInfiniiVision",
    "scpi-ganged-supply": "tools.bench.drivers.ganged_supply:GangedSupply",
    "rs-scope": "tools.bench.drivers.rs_scope:RsScope",
    "tek-scope": "tools.bench.drivers.tek_scope:TekScope",
    "siglent-sds": "tools.bench.drivers.siglent:SiglentSds",
    "siglent-sds1000x-e": "tools.bench.drivers.siglent:SiglentSds1000xe",
    "siglent-spd3303x": "tools.bench.drivers.siglent:SiglentSpd3303x",
    "siglent-sdg": "tools.bench.drivers.siglent:SiglentSdg",
    "twin": "tools.bench.drivers.twin:TwinInstrument",
    "saleae": "tools.bench.drivers.saleae:SaleaeLogic",
    "sigrok": "tools.bench.drivers.sigrok:SigrokInstrument",
    "sim": "tools.bench.drivers.sim:SimInstrument",
    "digilent-waveforms": "tools.bench.drivers.digilent:DigilentWaveforms",
    "joulescope": "tools.bench.drivers.joulescope:Joulescope",
    "ppk2": "tools.bench.drivers.ppk2:Ppk2",
    "pyocd": "tools.bench.drivers.pyocd_probe:PyocdProbe",
    "pymcuprog": "tools.bench.drivers.pymcuprog_nedbg:PymcuprogNedbg",
    "mplab": "tools.bench.drivers.mplab_cli:MplabCli",
    "jlink": "tools.bench.drivers.jlink:JLinkProbe",
}


@dataclass
class DriverInfo:
    name: str
    where: str                  # "builtin", "entry point <dist>", "user <file>"
    target: str | type          # "module:Class", or the class

    def load(self) -> type:
        if isinstance(self.target, type):
            return self.target
        mod, _, cls = self.target.partition(":")
        try:
            obj = getattr(importlib.import_module(mod), cls)
        except (ImportError, AttributeError) as e:
            raise InstrumentError(f"driver {self.name} ({self.target}): {e}") \
                from None
        if not (isinstance(obj, type) and issubclass(obj, Instrument)):
            raise InstrumentError(f"driver {self.name}: {self.target} is not "
                                  "an Instrument")
        return obj


def _user_drivers() -> dict[str, DriverInfo]:
    found = {}
    folder = models.user_home() / "drivers"
    for path in sorted(folder.glob("*.py")):
        name = f"pp_bench_user_{path.stem}"
        spec = importlib.util.spec_from_file_location(name, path)
        if spec is None or spec.loader is None:
            continue
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        try:
            spec.loader.exec_module(module)
        except Exception as e:      # a broken user file must not stop the rest
            found[f"!{path.name}"] = DriverInfo(f"!{path.name}",
                                                f"user {path} (failed: {e})",
                                                "")
            continue
        for _, cls in inspect.getmembers(module, inspect.isclass):
            if issubclass(cls, Instrument) and cls.__module__ == name \
                    and cls.driver:
                found.setdefault(cls.driver,
                                 DriverInfo(cls.driver, f"user {path}", cls))
    return found


def drivers() -> dict[str, DriverInfo]:
    """Every driver: name -> where it comes from."""
    found = {n: DriverInfo(n, "builtin", t) for n, t in BUILTIN.items()}
    for ep in entry_points(group=ENTRY_POINT_GROUP):
        dist = getattr(ep, "dist", None)
        found.setdefault(ep.name, DriverInfo(
            ep.name, f"entry point {dist.name if dist else ''}".strip(),
            ep.value))
    for name, info in _user_drivers().items():
        found.setdefault(name, info)
    return found


def driver_class(name: str) -> type:
    info = drivers().get(name)
    if info is None or not info.target:
        raise InstrumentError(f"no instrument driver {name!r}; known: "
                              f"{', '.join(n for n in drivers() if n[0] != '!')}")
    return info.load()


def create(iid: str, entry: dict, audit: AuditLog | None = None,
           **kw) -> Instrument:
    """The instrument a bench file's entry describes (not opened)."""
    entry = dict(entry)
    model = None
    if "model" in entry:
        model = models.find(entry.pop("model"))
    name = entry.pop("driver", None) or (model.driver if model else None)
    if name is None:
        raise InstrumentError(f"{iid}: no driver")
    cls = driver_class(name)
    return cls(iid, model=model, options=entry, audit=audit, **kw)


def list_drivers() -> list[dict]:
    out = []
    for name, info in sorted(drivers().items()):
        d = {"name": name, "from": info.where}
        if info.target:
            try:
                cls = info.load()
                d["capabilities"] = cls.supported()
                d["description"] = cls.description
            except InstrumentError as e:
                d["error"] = str(e)
        out.append(d)
    return out


def list_models() -> list[dict]:
    return [{"id": m.id, "name": m.name, "driver": m.driver,
             "capabilities": m.capabilities,
             "manual": [x.get("title", "") for x in m.manual],
             "file": str(m.path) if m.path else None}
            for m in models.models().values()]


def discover(*, visa: bool = True, saleae: bool = True, sigrok: bool = True,
             visa_backend: str = "", saleae_port: int = 10430,
             sigrok_drivers: list[str] | None = None,
             sdk: bool = False) -> dict:
    """What is connected, by kind; each kind's errors are reported, not
    raised, so one missing tool does not hide the others. @sdk adds what
    the vendor-SDK drivers list (discover_drivers)."""
    out = {"visa": [], "saleae": [], "sigrok": [], "errors": {}}
    if visa:
        from .drivers.scpi import discover_visa
        try:
            out["visa"] = discover_visa(visa_backend)
        except Exception as e:
            out["errors"]["visa"] = str(e)
    if saleae:
        from .drivers.saleae import discover as discover_saleae
        try:
            out["saleae"] = discover_saleae(saleae_port)
        except Exception as e:
            out["errors"]["saleae"] = str(e)
    if sigrok:
        from .drivers.sigrok import discover as discover_sigrok
        try:
            out["sigrok"] = discover_sigrok(sigrok_drivers)
        except Exception as e:
            out["errors"]["sigrok"] = str(e)
    if sdk:
        out["sdk"] = discover_drivers(out["errors"])
    return out


def discover_drivers(errors: dict | None = None) -> list[dict]:
    """Ask every driver class that has a `discover` callable (a vendor
    SDK's device list: Digilent, Joulescope, PPK2, debug probes) what is
    connected. Listing only: nothing is opened or changed. A driver whose
    SDK is missing reports that under errors["<driver>"]."""
    found = []
    for name, info in sorted(drivers().items()):
        if not info.target:
            continue
        try:
            fn = getattr(info.load(), "discover", None)
            if callable(fn):
                found += fn()
        except Exception as e:
            if errors is not None:
                errors[name] = str(e)
    return found
