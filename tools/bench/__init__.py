# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The bench layer: real instruments and the twin behind one interface.

Calls name board nets ("pin:PC0", "rail:3V3"), so the same session runs
on the twin and on a bench of real instruments, and the two can be
diffed. docs/design/bench.md is the design; playbooks/instruments/
README.md says how to add an instrument.

    from tools.bench import Bench, Session, Plan, DecodeStep
    with Bench.load("desk.yaml") as bench:
        cap = bench.capture_logic(["pin:PC0"], 0.05)

Modules: vocabulary (capabilities, quantities, units), results (the four
result formats), capabilities (the driver interfaces), model (instrument
model files), registry (drivers and discovery), benchfile (the wiring),
safety, bench (the net-level API), decode, measure, compare, session.
py -m tools.bench is the command line; tools/pp_mcp/lab.py the MCP tools.
"""

from .bench import Bench, BenchError
from .capabilities import Instrument, InstrumentError, Unsupported
from .results import (AnalogCapture, AnalogTrace, DigitalTrace, Frame, Frames,
                      LogicCapture, Measurement, result_from_json)
from .safety import ApprovalDenied, Limit, SafetyError
from .session import DecodeStep, MeasureStep, Plan, Session, SupplyStep
from .vocabulary import ChannelSetup, Trigger, Waveform

__all__ = ["Bench", "BenchError", "Instrument", "InstrumentError",
           "Unsupported", "AnalogCapture", "AnalogTrace", "DigitalTrace",
           "Frame", "Frames", "LogicCapture", "Measurement",
           "result_from_json", "ApprovalDenied", "Limit", "SafetyError",
           "DecodeStep", "MeasureStep", "Plan", "Session", "SupplyStep",
           "ChannelSetup", "Trigger", "Waveform"]
