# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Fake vendor SDKs for the SDK drivers' tests: no hardware, no SDK.

- FakeDwf: the WaveForms dwf library at the ctypes level (the driver's
  real ctypes calls land here), modelling an Analog Discovery 2-like
  device with W1 looped back to scope CH1 and DigitalOut looped back to
  DigitalIn.
- FakeJoulescope: the joulescope package's v1 API surface the driver uses.
- FakePpk2Port: a serial port speaking the PPK2 protocol.
- Probe fakes for pyOCD, pymcuprog, MPLAB IPECMD/MDB and pylink.
Every fake records its calls so tests can check what was sent."""

from __future__ import annotations

import ctypes
import math
from types import SimpleNamespace


def val(x):
    if isinstance(x, ctypes.Array):
        return x
    return getattr(x, "value", x)


def put(ref, value):
    ref._obj.value = value


# -- Digilent WaveForms ---------------------------------------------------------------

class FakeDwf:
    """dwf.h at the ctypes level. Supplies: V+ (Enable, Voltage 0.5..5 V
    with a voltage readback), V- (Enable, Voltage -5..-0.5 V), "USB"
    (readbacks only, so not a supply)."""

    def __init__(self, name="Analog Discovery 2", serial="SN:210321ABCDEF",
                 devid=3, current_node=False):
        self.devices = [(name, serial, devid)]
        self.calls: list[tuple] = []
        self.fail: dict[str, str] = {}
        self.last_error = b""
        self.aio = {"V+": {"label": "V+", "nodes": [
                        (1, (0.0, 1.0, 2), None),
                        (2, (0.5, 5.0, 451), (0.0, 6.0))]},
                    "V-": {"label": "V-", "nodes": [
                        (1, (0.0, 1.0, 2), None),
                        (2, (-5.0, -0.5, 451), None)]},
                    "USB Monitor": {"label": "USB", "nodes": [
                        (2, (0.0, 0.0, 0), (0.0, 6.0)),
                        (3, (0.0, 0.0, 0), (0.0, 1.0))]}}
        if current_node:
            self.aio["V+"]["nodes"].append((3, (0.0, 0.8, 81), (0.0, 1.0)))
        self.aio_names = list(self.aio)
        self.aio_values: dict[tuple[int, int], float] = {}
        self.master = 0
        self.aout = [dict(on=False, func=0, freq=1000.0, amp=0.0, offset=0.0,
                          sym=50.0) for _ in range(2)]
        self.dout = [dict(enabled=False, type=0, div=1, low=1, high=1,
                          data=b"", count=0) for _ in range(16)]
        self.dout_running = False
        self.ain = dict(freq=1e6, n=100, enabled={}, range={}, offset={})
        self.din = dict(div=1, fmt=16, n=100)

    def names(self):
        return [c[0] for c in self.calls]

    def args(self, name):
        return [c[1:] for c in self.calls if c[0] == name]

    def __getattr__(self, name):
        if not name.startswith("FDwf"):
            raise AttributeError(name)
        handler = getattr(self, "_" + name, None)

        def call(*args):
            self.calls.append((name, *[val(a) for a in args]))
            if name in self.fail:
                self.last_error = self.fail[name].encode()
                return 0
            if handler is not None:
                r = handler(*args)
                return 1 if r is None else r
            return 1
        return call

    # enumeration and device
    def _FDwfGetLastErrorMsg(self, buf):
        buf.value = self.last_error

    def _FDwfEnum(self, flt, n):
        put(n, len(self.devices))

    def _FDwfEnumDeviceName(self, i, buf):
        buf.value = self.devices[val(i)][0].encode()

    def _FDwfEnumSN(self, i, buf):
        buf.value = self.devices[val(i)][1].encode()

    def _FDwfEnumDeviceType(self, i, devid, ver):
        put(devid, self.devices[val(i)][2])
        put(ver, 1)

    def _FDwfDeviceOpen(self, i, h):
        put(h, 7)

    # facts
    def _FDwfAnalogInChannelCount(self, h, n):
        put(n, 2)

    def _FDwfAnalogInBitsInfo(self, h, n):
        put(n, 14)

    def _FDwfAnalogInFrequencyInfo(self, h, lo, hi):
        put(lo, 1e3), put(hi, 100e6)

    def _FDwfAnalogInBufferSizeInfo(self, h, lo, hi):
        put(lo, 16), put(hi, 8192)

    def _FDwfAnalogInChannelRangeInfo(self, h, lo, hi, steps):
        put(lo, 0.5), put(hi, 50.0), put(steps, 2)

    def _FDwfDigitalInBitsInfo(self, h, n):
        put(n, 16)

    def _FDwfDigitalInInternalClockInfo(self, h, hz):
        put(hz, 100e6)

    def _FDwfDigitalInBufferSizeInfo(self, h, n):
        put(n, 4096)

    def _FDwfAnalogOutCount(self, h, n):
        put(n, 2)

    def _FDwfDigitalOutCount(self, h, n):
        put(n, 16)

    def _FDwfDigitalOutInternalClockInfo(self, h, hz):
        put(hz, 100e6)

    def _FDwfDigitalOutDataInfo(self, h, ch, n):
        put(n, 1024)

    def _FDwfAnalogIOChannelCount(self, h, n):
        put(n, len(self.aio))

    def _FDwfAnalogIOChannelName(self, h, ch, name, label):
        key = self.aio_names[val(ch)]
        name.value, label.value = key.encode(), self.aio[key]["label"].encode()

    def _node(self, ch, nd):
        return self.aio[self.aio_names[val(ch)]]["nodes"][val(nd)]

    def _FDwfAnalogIOChannelInfo(self, h, ch, n):
        put(n, len(self.aio[self.aio_names[val(ch)]]["nodes"]))

    def _FDwfAnalogIOChannelNodeInfo(self, h, ch, nd, kind):
        put(kind, self._node(ch, nd)[0])

    def _FDwfAnalogIOChannelNodeSetInfo(self, h, ch, nd, lo, hi, steps):
        s = self._node(ch, nd)[1]
        put(lo, s[0]), put(hi, s[1]), put(steps, s[2])

    def _FDwfAnalogIOChannelNodeStatusInfo(self, h, ch, nd, lo, hi, steps):
        s = self._node(ch, nd)[2] or (0.0, 0.0)
        put(lo, s[0]), put(hi, s[1]), put(steps, 0)

    # analog IO state
    def _FDwfAnalogIOChannelNodeSet(self, h, ch, nd, value):
        self.aio_values[(val(ch), val(nd))] = val(value)

    def _FDwfAnalogIOChannelNodeGet(self, h, ch, nd, out):
        put(out, self.aio_values.get((val(ch), val(nd)), 0.0))

    def _FDwfAnalogIOEnableSet(self, h, on):
        self.master = val(on)

    def _FDwfAnalogIOEnableGet(self, h, out):
        put(out, self.master)

    def _FDwfAnalogIOChannelNodeStatus(self, h, ch, nd, out):
        on = self.master and self.aio_values.get((val(ch), 0), 0)
        put(out, self.aio_values.get((val(ch), val(nd)), 0.0) if on else 0.0)

    def supply(self, label):
        ch = self.aio_names.index(next(k for k, a in self.aio.items()
                                       if a["label"] == label))
        on = bool(self.master and self.aio_values.get((ch, 0), 0) > 0.5)
        return on, self.aio_values.get((ch, 1))

    # analog out
    def _FDwfAnalogOutNodeAmplitudeInfo(self, h, ch, node, lo, hi):
        put(lo, 0.0), put(hi, 5.0)

    def _FDwfAnalogOutNodeOffsetInfo(self, h, ch, node, lo, hi):
        put(lo, -5.0), put(hi, 5.0)

    def _FDwfAnalogOutNodeFrequencyInfo(self, h, ch, node, lo, hi):
        put(lo, 0.0), put(hi, 12e6)

    def _FDwfAnalogOutNodeFunctionSet(self, h, ch, node, f):
        self.aout[val(ch)]["func"] = val(f)

    def _FDwfAnalogOutNodeFrequencySet(self, h, ch, node, f):
        self.aout[val(ch)]["freq"] = val(f)

    def _FDwfAnalogOutNodeAmplitudeSet(self, h, ch, node, a):
        self.aout[val(ch)]["amp"] = val(a)

    def _FDwfAnalogOutNodeOffsetSet(self, h, ch, node, o):
        self.aout[val(ch)]["offset"] = val(o)

    def _FDwfAnalogOutConfigure(self, h, ch, start):
        self.aout[val(ch)]["on"] = bool(val(start))

    # analog in: CH1 sees W1
    def _FDwfAnalogInFrequencySet(self, h, f):
        self.ain["freq"] = val(f)

    def _FDwfAnalogInBufferSizeSet(self, h, n):
        self.ain["n"] = val(n)

    def _FDwfAnalogInStatus(self, h, read, sts):
        put(sts, 2)

    def _FDwfAnalogInStatusData(self, h, ch, buf, n):
        w = self.aout[0]
        for k in range(val(n)):
            t = k / self.ain["freq"]
            if val(ch) != 0 or not w["on"]:
                x = 0.0
            elif w["func"] == 1:
                x = w["offset"] + w["amp"] * math.sin(2 * math.pi * w["freq"] * t)
            elif w["func"] == 2:
                x = w["offset"] + (w["amp"] if (t * w["freq"]) % 1 < 0.5
                                   else -w["amp"])
            else:
                x = w["offset"]
            buf[k] = x

    # digital in: DIO0 a 1 kHz square; DIO3 whatever DigitalOut 3 plays
    def _FDwfDigitalInDividerSet(self, h, d):
        self.din["div"] = val(d)

    def _FDwfDigitalInSampleFormatSet(self, h, f):
        self.din["fmt"] = val(f)

    def _FDwfDigitalInBufferSizeSet(self, h, n):
        self.din["n"] = val(n)

    def _FDwfDigitalInStatus(self, h, read, sts):
        put(sts, 2)

    def _FDwfDigitalInStatusData(self, h, buf, nbytes):
        rate = 100e6 / self.din["div"]
        width = self.din["fmt"] // 8
        d3 = self.dout[3]
        for k in range(val(nbytes) // width):
            t = k / rate
            word = 1 if (t * 1000) % 1 < 0.5 else 0
            if self.dout_running and d3["enabled"] and d3["type"] == 0:
                period = (d3["low"] + d3["high"]) * d3["div"] / 100e6
                if (t % period) < d3["low"] * d3["div"] / 100e6:
                    pass
                else:
                    word |= 1 << 3
            for b in range(width):
                buf[k * width + b] = (word >> (8 * b)) & 0xFF

    # digital out
    def _FDwfDigitalOutTypeSet(self, h, ch, t):
        self.dout[val(ch)]["type"] = val(t)

    def _FDwfDigitalOutDividerSet(self, h, ch, d):
        self.dout[val(ch)]["div"] = val(d)

    def _FDwfDigitalOutCounterSet(self, h, ch, lo, hi):
        self.dout[val(ch)].update(low=val(lo), high=val(hi))

    def _FDwfDigitalOutDataSet(self, h, ch, buf, n):
        self.dout[val(ch)].update(data=bytes(buf), count=val(n))

    def _FDwfDigitalOutEnableSet(self, h, ch, on):
        self.dout[val(ch)]["enabled"] = bool(val(on))

    def _FDwfDigitalOutConfigure(self, h, start):
        self.dout_running = bool(val(start))


# -- Joulescope -------------------------------------------------------------------------

class FakeJsDevice:
    def __init__(self, serial="002345", model="js220", current=0.0125,
                 voltage=3.3):
        self.serial_number, self.model = serial, model
        self.current, self.voltage = current, voltage
        self.calls: list[tuple] = []
        self.params = {"i_range": "auto"}       # as a person left it
        self.buffer_duration = 2.0
        self.output_sampling_frequency = 1000
        self.stream_buffer = SimpleNamespace(sample_id_range=(0, 0),
                                             samples_get=self._samples_get)

    def __str__(self):
        return f"{self.model}-{self.serial_number}"

    def open(self, mode=None, **kw):
        self.calls.append(("open", mode))

    def close(self):
        self.calls.append(("close",))

    def stop(self):
        self.calls.append(("stop",))

    def parameter_set(self, name, value):
        self.calls.append(("parameter_set", name, value))
        self.params[name] = value

    def parameter_get(self, name):
        return self.params[name]

    def _data(self, n, fields):
        return {"signals": {f: {"value": [
            {"current": self.current, "voltage": self.voltage,
             "power": self.current * self.voltage}[f]
            * (1 + 0.01 * ((k % 2) * 2 - 1)) for k in range(n)],
            "units": ""} for f in fields}}

    def read(self, contiguous_duration=None, out_format=None, fields=None,
             **kw):
        self.calls.append(("read", contiguous_duration, out_format))
        return self._data(int(contiguous_duration *
                              self.output_sampling_frequency), fields)

    def start(self, stop_fn=None, duration=None, **kw):
        self.calls.append(("start", duration))
        n = int(duration * self.output_sampling_frequency)
        self.stream_buffer.sample_id_range = (0, n + 10)
        stop_fn(0, "")

    def _samples_get(self, start, stop, fields=None):
        self.calls.append(("samples_get", start, stop))
        return self._data(stop - start, fields)


class FakeJoulescope:
    def __init__(self, devices):
        self.devices = devices
        self.scans: list = []

    def scan(self, config=None):
        self.scans.append(config)
        return list(self.devices)


# -- Nordic PPK2 ------------------------------------------------------------------------

PPK2_META = (b"Calibrated: 0\nR0: 1000.0\nR1: 100.0\nR2: 10.0\nR3: 1.0\n"
             b"R4: 0.05\nGS0: 1\nGS1: 1\nGS2: 1\nGS3: 1\nGS4: 1\n"
             b"GI0: 1\nGI1: 1\nGI2: 1\nGI3: 1\nGI4: 1\nO0: 0\nO1: 0\n"
             b"O2: 0\nO3: 0\nO4: 0\nVDD: 3000\nHW: 9173\nmode: 2\nEND\n")


def ppk2_word(adc, rng, counter, logic):
    return (adc & 0x3FFF) | (rng & 7) << 14 | (counter & 0x3F) << 18 | \
        (logic & 0xFF) << 24


class FakePpk2Port:
    """Speaks the PPK2 protocol: GetMetadata answers; AverageStart streams
    samples (ADC 1000 in range 0, D0 toggling every 50 samples, so a
    1 kHz square at 100 kS/s), with an optional gap in the counter."""

    def __init__(self, drop_after=None):
        self.written: list[bytes] = []
        self.out = bytearray()
        self.streaming = False
        self.k = 0
        self.drop_after = drop_after
        self.closed = False

    @property
    def in_waiting(self):
        return len(self.out) if not self.streaming else 4096

    def reset_input_buffer(self):
        self.out.clear()

    def write(self, data):
        self.written.append(bytes(data))
        cmd = data[0]
        if cmd == 0x19:
            self.out += PPK2_META
        elif cmd == 0x06:
            self.streaming, self.k = True, 0
        elif cmd == 0x07:
            self.streaming = False

    def read(self, n):
        if self.streaming:
            chunk = bytearray()
            for _ in range(max(1, n // 4)):
                k = self.k
                self.k += 1
                if self.drop_after is not None and k == self.drop_after:
                    self.k += 5         # five samples lost
                logic = (k // 50) % 2
                chunk += ppk2_word(1000, 0, self.k - 1, logic).to_bytes(
                    4, "little")
            return bytes(chunk)
        got = bytes(self.out[:n])
        del self.out[:n]
        return got

    def close(self):
        self.closed = True

    def commands(self):
        return [w.hex(" ") for w in self.written]


# -- programmers ------------------------------------------------------------------------

class FakeTarget:
    def __init__(self, flash=(0x0, 0x7FFFF)):
        self.calls: list[str] = []
        self.memory_map = SimpleNamespace(get_boot_memory=lambda: SimpleNamespace(
            start=flash[0], end=flash[1]))

    def reset_and_halt(self):
        self.calls.append("reset_and_halt")

    def reset(self):
        self.calls.append("reset")

    def resume(self):
        self.calls.append("resume")

    def halt(self):
        self.calls.append("halt")


class FakePyocd:
    """session_factory, file_programmer and probe_lister for PyocdProbe."""

    def __init__(self, probes=(("ATML3203081800001234", "EDBG CMSIS-DAP"),)):
        self.probes = list(probes)
        self.target = FakeTarget()
        self.sessions: list[tuple] = []
        self.programmed: list[tuple] = []
        self.closed = 0

    def lister(self):
        return list(self.probes)

    def factory(self, serial, options):
        self.sessions.append((serial, dict(options)))
        fake = self

        class Sess:
            target = fake.target

            def close(self):
                fake.closed += 1
        return Sess()

    def file_programmer(self, sess, **kw):
        fake = self

        class FP:
            def program(self, path, file_format=None):
                fake.programmed.append((path, file_format, kw))
        return FP()


class FakeHidTool:
    def __init__(self, serial, product="nEDBG CMSIS-DAP"):
        self.serial_number, self.product_string = serial, product
        self.manufacturer_string = "Microchip"


class FakeBackend:
    tools = [FakeHidTool("MCHP3290021800001234")]
    instances: list = []

    def __init__(self):
        self.calls: list[tuple] = []
        self.verify_ok = True
        FakeBackend.instances.append(self)

    @staticmethod
    def get_available_hid_tools(serialnumber_substring="", tool_name=None):
        return list(FakeBackend.tools)

    def connect_to_tool(self, conn):
        self.calls.append(("connect_to_tool", conn.serialnumber))

    def start_session(self, cfg):
        self.calls.append(("start_session", cfg.device))

    def erase(self, memory_name=None, address=None):
        self.calls.append(("erase", memory_name, address))

    def write_hex_to_target(self, path):
        self.calls.append(("write_hex_to_target", path))

    def verify_hex(self, path):
        self.calls.append(("verify_hex", path))
        return self.verify_ok

    def hold_in_reset(self):
        self.calls.append(("hold_in_reset",))

    def release_from_reset(self):
        self.calls.append(("release_from_reset",))

    def end_session(self):
        self.calls.append(("end_session",))

    def disconnect_from_tool(self):
        self.calls.append(("disconnect_from_tool",))


class FakeSessionConfig:
    def __init__(self, device):
        self.device, self.packpath = device, None


class FakeConn:
    def __init__(self, serialnumber=None, tool_name=None):
        self.serialnumber, self.tool_name = serialnumber, tool_name


def fake_pymcuprog():
    return SimpleNamespace(
        Backend=FakeBackend, SessionConfig=FakeSessionConfig,
        ToolUsbHidConnection=FakeConn,
        flash_info=lambda device: {"hexfile_address": 0, "size": 0x10000})


class FakeRunner:
    """IPECMD and MDB: records each command line."""

    def __init__(self, tools="1) PICkit 5 S.No: BUR123456789\n", code=0,
                 mdb_out="Programming target...\nProgram succeeded.\n"):
        self.cmds: list[list[str]] = []
        self.tools, self.code, self.mdb_out = tools, code, mdb_out
        self.scripts: list[str] = []

    def __call__(self, cmd, timeout):
        self.cmds.append(list(cmd))
        if cmd[1:] == ["-T"]:
            return 0, self.tools
        if cmd[0].endswith(("mdb.bat", "mdb.sh", "mdb")):
            from pathlib import Path
            self.scripts.append(Path(cmd[1]).read_text())
            return self.code, self.mdb_out
        return self.code, "Operation Succeeded\n" if not self.code else \
            "Programming failed\n"


class FakeJLinkModule:
    def __init__(self, serials=(123456789,)):
        self.serials = list(serials)
        self.calls: list[tuple] = []
        mod = self

        class JLink:
            def connected_emulators(self, host=1):
                return [SimpleNamespace(SerialNumber=s) for s in mod.serials]

            def __getattr__(self, name):
                if name in ("erase", "disable_dialog_boxes"):
                    raise AssertionError(f"JLink.{name} must never be called")

                def call(*a, **kw):
                    mod.calls.append((name, *a, *sorted(kw.items())))
                return call
        self.JLink = JLink
        self.enums = SimpleNamespace(JLinkInterfaces=SimpleNamespace(SWD=1,
                                                                     JTAG=0))

    def names(self):
        return [c[0] for c in self.calls]
