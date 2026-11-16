# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Supplies whose outputs share one on/off switch: OUTPut ON turns on every
output, OUTPut OFF turns them all off. The Keysight (Agilent, HP) E3631A
(three outputs: "This command enables or disables all three outputs",
E3631A User's Guide E3631-90002, OUTPut[:STATe]) and the E3646A-E3649A
(two) are such supplies; their model files name this driver
(tools/bench/models/keysight-e3631a.yaml, keysight-e3646a.yaml).

The bench arms outputs one at a time. On such a supply, turning on the
armed output would also turn on the others at whatever voltage they are
set to: from the front panel, from an earlier session, from a memory
recall. So before OUTPut ON this driver reads the setpoint of every
output (the table's "ganged_outputs", including any the model file does
not offer, such as the E3631A's -25 V one) and refuses unless each other
output is either at 0 V or was set during this session, through the
bench's safety layer. The audit log says which other outputs come on.

Turning one output off turns them all off: that is always allowed (it is
what all_off() and every error path want).
"""

from __future__ import annotations

from ..capabilities import InstrumentError
from .scpi import ScpiInstrument

ZERO_V = 0.0005         # a setpoint at or below this counts as 0 V


class GangedSupply(ScpiInstrument):
    driver = "scpi-ganged-supply"
    description = ("SCPI supply whose outputs turn on and off together "
                   "(model file; E3631A, E3646A-E3649A)")

    def __init__(self, id, **kw):
        super().__init__(id, **kw)
        self._set: dict[str, float] = {}

    def set_voltage(self, channel, volts):
        super().set_voltage(channel, volts)
        self._set[str(channel)] = volts

    def setpoint(self, channel: str) -> float:
        """The voltage @channel is set to (not what it measures)."""
        return self._number(self.query(self.cmd(
            "voltage_query", **self._fill(channel))))

    def set_supply_output(self, channel, on):
        if on:
            others = []
            for out in self.scpi.get("ganged_outputs") or []:
                out = str(out)
                if out == str(channel):
                    continue
                volts = self.setpoint(out)
                if out in self._set:
                    others.append(f"{out} ({volts:g} V)")
                elif abs(volts) > ZERO_V:
                    raise InstrumentError(
                        f"{self.id}: OUTPut ON would also turn on output {out}"
                        f", which is set to {volts:g} V and was not set by "
                        "this session: set it through the bench (armed) or "
                        "to 0 V first")
            if others:
                self.log("note", f"output on: {channel}, and with it "
                         + ", ".join(others))
        super().set_supply_output(channel, on)
