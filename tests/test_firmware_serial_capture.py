import importlib.util
import io
import json
from pathlib import Path
from types import SimpleNamespace
import pytest

SPEC = importlib.util.spec_from_file_location("pp_serial_capture", Path(__file__).resolve().parents[1] / "vscode/hardware-worker/serial_capture.py")
helper = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(helper)


class Port:
    def __init__(self, chunks):
        self.chunks = iter(chunks)
        self.in_waiting = 1

    def read(self, size):
        return next(self.chunks, b"")


def test_serial_stops_at_complete_line_not_partial_exit(monkeypatch):
    clock = iter(n / 100 for n in range(1000))
    monkeypatch.setattr(helper.time, "monotonic", lambda: next(clock))
    result = helper.capture(Port([b"PASS\r\nPP:EXIT 1", b"2\r\n"]), {"completion_line": "PP:EXIT 0", "timeout_ms": 1000})
    assert result["reason"] == "firmware_exit"
    assert result["text"] == "PASS\nPP:EXIT 12\n"


def test_serial_timeout_is_not_success(monkeypatch):
    clock = iter(n / 100 for n in range(1000))
    monkeypatch.setattr(helper.time, "monotonic", lambda: next(clock))
    result = helper.capture(Port([b"PASS\nDONE"]), {"completion_line": "DONE", "timeout_ms": 100})
    assert result["reason"] == "timeout"


def test_serial_output_is_bounded():
    result = helper.capture(Port([b"x" * 4096] * 20), {"completion_line": "DONE", "timeout_ms": 1000})
    assert result["reason"] == "output_limit" and result["bytes"] == 65536


def test_explicit_larger_capture_preserves_raw_bytes_and_complete_framing():
    import base64,hashlib
    raw=b'\xff'+('width-data '+'x'*2000+'\r\n').encode()*40+b'PP:EXIT 0\r\n'
    chunks=[raw[i:i+4096] for i in range(0,len(raw),4096)]
    result=helper.capture(Port(chunks),dict(completion_line='PP:EXIT 0',timeout_ms=1000,max_bytes=131072))
    assert len(raw)>65536 and result['reason']=='complete' and result['bytes']==len(raw)
    assert base64.b64decode(result['raw_base64'])==raw and result['raw_sha256']==hashlib.sha256(raw).hexdigest()
    legacy=helper.capture(Port(chunks),dict(completion_line='PP:EXIT 0',timeout_ms=1000))
    assert legacy['reason']=='output_limit' and legacy['bytes']==65536


@pytest.mark.parametrize('bound',[None,True,0,1023,262145,'131072',1.5])
def test_invalid_capture_bound_is_rejected_before_reading(bound):
    class Forbidden:
        def read(self,*args):raise AssertionError('Invalid capture must not read a port')
    with pytest.raises(ValueError,match='max_bytes'):
        helper.capture(Forbidden(),dict(completion_line='DONE',timeout_ms=1000,max_bytes=bound))


def test_explicit_capture_limit_is_inclusive_and_overflow_stays_incomplete():
    raw=b'x'*(1024-len(b'\nDONE\n'))+b'\nDONE\n'
    exact=helper.capture(Port([raw]),dict(completion_line='DONE',timeout_ms=1000,max_bytes=1024))
    assert exact['reason']=='complete' and exact['bytes']==1024
    overflow=helper.capture(Port([raw+b'x']),dict(completion_line='DONE',timeout_ms=1000,max_bytes=1024))
    assert overflow['reason']=='output_limit' and overflow['bytes']==1024


def test_framing_keeps_startup_noise_and_checks_one_complete_cycle():
    result = helper.capture(Port([b"\xffPASS\nPP:EXIT 0\n", b"PASS\nPP:EXIT 0\n"]),
                            {"start_line": "PASS", "completion_line": "PP:EXIT 0", "timeout_ms": 1000})
    assert result["text"] == "PASS\nPP:EXIT 0\n"
    assert result["startup_text"] == "\ufffdPASS\nPP:EXIT 0\n"
    assert result["reason"] == "complete" and result["synchronized"]


def test_framing_never_discards_a_firmware_failure():
    result = helper.capture(Port([b"bad\nPP:EXIT 1\n", b"PASS\nPP:EXIT 0\n"]),
                            {"start_line": "PASS", "completion_line": "PP:EXIT 0", "timeout_ms": 1000})
    assert result["reason"] == "firmware_exit" and "PP:EXIT 1" in result["text"]


def test_exact_identity_and_readiness_precede_capture(monkeypatch, capsys):
    import serial
    from serial.tools import list_ports
    class Physical(Port):
        def __init__(self):
            super().__init__([b"PASS\nDONE\n"])
            self.opened = self.closed = self.cleared = False
        def open(self):
            self.opened = True
        def reset_input_buffer(self):
            self.cleared = True
        def close(self):
            self.closed = True
    port = Physical()
    monkeypatch.setattr(serial, "Serial", lambda: port)
    monkeypatch.setattr(list_ports, "comports", lambda: [SimpleNamespace(device="COM_TEST", serial_number="EXACT")])
    monkeypatch.setattr(helper.sys, "stdin", io.StringIO(json.dumps({"usb_serial": "exact", "baud": 115200, "timeout_ms": 1000, "completion_line": "DONE"}) + "\nstart\n"))
    helper.main()
    events = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert events[0] == {"event": "ready", "port": "COM_TEST", "usb_serial": "EXACT"}
    assert events[1]["reason"] == "complete" and port.opened and port.cleared and port.closed


@pytest.mark.parametrize("count", [0, 2])
def test_ambiguous_or_missing_physical_identity_is_refused(monkeypatch, count):
    import serial
    from serial.tools import list_ports
    def forbidden():
        raise AssertionError("Must not open an unidentified physical port")
    monkeypatch.setattr(serial, "Serial", forbidden)
    monkeypatch.setattr(list_ports, "comports", lambda: [SimpleNamespace(device="COM_TEST", serial_number="EXACT")] * count)
    monkeypatch.setattr(helper.sys, "stdin", io.StringIO('{"usb_serial":"EXACT"}\n'))
    with pytest.raises(RuntimeError, match="exactly one"):
        helper.main()


def test_port_inventory_never_opens_a_port(monkeypatch, capsys):
    import serial
    from serial.tools import list_ports
    def forbidden():
        raise AssertionError('Inventory must not open a serial port')
    monkeypatch.setattr(serial, 'Serial', forbidden)
    monkeypatch.setattr(list_ports, 'comports', lambda: [SimpleNamespace(device='COM_TEST', serial_number='EXACT', vid=1003, pid=8565, description='Nano')])
    monkeypatch.setattr(helper.sys, 'argv', ['serial_capture.py', '--list'])
    helper.main()
    assert json.loads(capsys.readouterr().out)['ports'][0]['usb_serial'] == 'EXACT'


@pytest.mark.parametrize('line',[
    '{}\n','{"command":"stop","write_base64":"eA=="}\n',
    '{"command":"start","write_base64":"eA==","extra":1}\n',
    '{"command":"start","write_base64":"!bad!"}\n',
    '{"command":"start","write_base64":""}\n','start',
])
def test_start_stimulus_rejects_malformed_or_ambiguous_frames(line):
    with pytest.raises(ValueError):helper.start_stimulus(line)


def test_start_stimulus_legacy_capture_sends_nothing_and_explicit_bytes_are_bounded():
    import base64
    assert helper.start_stimulus('start\n') is None
    def frame(data):return json.dumps(dict(command='start',write_base64=base64.b64encode(data).decode()))+'\n'
    assert helper.start_stimulus(frame(bytes(range(256))*4))==bytes(range(256))*4
    with pytest.raises(ValueError):helper.start_stimulus(frame(b'x'*1025))


@pytest.mark.parametrize('short_write',[False,True])
def test_start_stimulus_is_written_only_after_exact_port_readiness_and_arm(monkeypatch,capsys,short_write):
    import base64,hashlib,serial
    from serial.tools import list_ports
    actions=[];payload=b'fresh challenge\n'
    class Physical(Port):
        def __init__(self):super().__init__([b'PASS\nDONE\n'])
        def open(self):actions.append('open')
        def reset_input_buffer(self):actions.append('clear')
        def write(self,data):
            assert actions==['open','clear'];actions.append(('write',data));return len(data)-int(short_write)
        def close(self):actions.append('close')
    port=Physical();monkeypatch.setattr(serial,'Serial',lambda:port)
    monkeypatch.setattr(list_ports,'comports',lambda:[SimpleNamespace(device='COM_TEST',serial_number='EXACT')])
    request=json.dumps(dict(usb_serial='EXACT',baud=115200,timeout_ms=1000,completion_line='DONE'))+'\n'
    frame=json.dumps(dict(command='start',write_base64=base64.b64encode(payload).decode()))+'\n'
    monkeypatch.setattr(helper.sys,'stdin',io.StringIO(request+frame))
    if short_write:
        with pytest.raises(RuntimeError,match='partially'):helper.main()
    else:
        helper.main();events=[json.loads(line) for line in capsys.readouterr().out.splitlines()]
        assert events[0]['event']=='ready' and events[1]['start_transmission']['sha256']==hashlib.sha256(payload).hexdigest()
        assert events[1]['start_transmission']['bytes']==len(payload) and port.write_timeout==1
    assert actions==['open','clear',('write',payload),'close']
