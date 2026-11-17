# Copyright (c) 2026 Clifford Swartz. MIT.
"""Bounded physical UART capture. One JSON request on stdin; JSON events out."""
import json
import base64
import hashlib
import re
import sys
import time


def capture_limit(config):
    value = config.get('max_bytes', 65536)
    if type(value) is not int or not 1024 <= value <= 262144:
        raise ValueError('Serial max_bytes must be an integer from 1024 to 262144')
    return value


def start_stimulus(line):
    """Legacy capture sends nothing; an explicit bounded start may transmit."""
    if line == 'start\n':
        return None
    if not line.endswith('\n') or len(line) > 4096:
        raise ValueError('Invalid serial start frame')
    frame = json.loads(line)
    if not isinstance(frame, dict) or set(frame) != {'command', 'write_base64'} or frame['command'] != 'start':
        raise ValueError('Invalid serial start frame')
    value = frame['write_base64']
    if not isinstance(value, str):
        raise ValueError('Serial start stimulus must be canonical base64')
    data = base64.b64decode(value, validate=True)
    if not 1 <= len(data) <= 1024 or base64.b64encode(data).decode('ascii') != value:
        raise ValueError('Serial start stimulus must contain 1..1024 canonical bytes')
    return data


def capture(port, config):
    limit = capture_limit(config)
    start = time.monotonic()
    data = bytearray()
    reason = "timeout"
    synchronized = not config.get("start_line")
    start_index = 0
    while time.monotonic() - start < config["timeout_ms"] / 1000:
        chunk = port.read(min(port.in_waiting or 1, 4096))
        data.extend(chunk)
        if len(data) > limit:
            del data[limit:]
            reason = "output_limit"
            break
        # Only complete lines count. A partial PP:EXIT 1 must not become 12.
        lines = bytes(data).replace(b"\r\n", b"\n").replace(b"\r", b"\n").split(b"\n")[:-1]
        # A failing firmware exit always wins, including before synchronization.
        exits = [re.fullmatch(rb"PP:EXIT (\d+)", line) for line in lines]
        if any(m and int(m.group(1)) != 0 for m in exits):
            reason = "firmware_exit"
            break
        if not synchronized and config["start_line"].encode() in lines:
            start_index = lines.index(config["start_line"].encode())
            synchronized = True
        framed = lines[start_index:] if synchronized else []
        if config["completion_line"].encode() in framed:
            reason = "complete"
            break
        if any(re.fullmatch(rb"PP:EXIT \d+", line) for line in framed):
            reason = "firmware_exit"
            break
    text = data.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
    parts = text.split("\n")
    startup = "\n".join(parts[:start_index]) + ("\n" if start_index else "")
    return {"text": "\n".join(parts[start_index:]), "startup_text": startup, "synchronized": synchronized,
            "raw_sha256": hashlib.sha256(data).hexdigest(),
            "raw_base64": base64.b64encode(data).decode("ascii"),
            "reason": reason, "bytes": len(data), "duration_ms": round((time.monotonic() - start) * 1000)}


def main():
    from serial import Serial
    from serial.tools import list_ports
    if sys.argv[1:] == ["--list"]:
        print(json.dumps({"ports": [{"port": p.device, "usb_serial": p.serial_number or "", "vid": p.vid,
                                    "pid": p.pid, "description": p.description or ""}
                                   for p in list_ports.comports()]}), flush=True)
        return
    config = json.loads(sys.stdin.readline(16384))
    capture_limit(config)  # reject an invalid bound before opening a port
    matches = [p for p in list_ports.comports()
               if (p.serial_number or "").upper() == config["usb_serial"].upper()]
    if len(matches) != 1:
        raise RuntimeError("Expected exactly one physical UART with USB serial " + config["usb_serial"])
    port = Serial()
    port.port, port.baudrate, port.timeout, port.dtr = matches[0].device, config["baud"], 0.05, True
    try:
        port.open()
        port.reset_input_buffer()
        print(json.dumps({"event": "ready", "port": port.port, "usb_serial": matches[0].serial_number}), flush=True)
        # The parent arms capture only after confirming readiness and while the
        # target is still halted, so startup output cannot precede the reader.
        stimulus = start_stimulus(sys.stdin.readline(4097))
        transmission = None
        if stimulus is not None:
            port.write_timeout = 1
            started = time.monotonic()
            if port.write(stimulus) != len(stimulus):
                raise RuntimeError('Serial start stimulus was only partially written')
            transmission = dict(bytes=len(stimulus), sha256=hashlib.sha256(stimulus).hexdigest(),
                                duration_ms=round((time.monotonic()-started)*1000))
        result = capture(port, config)
        if transmission is not None:
            result['start_transmission'] = transmission
    finally:
        port.close()
    print(json.dumps({"event": "result", **result}), flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(json.dumps({"event": "error", "error": str(exc)}), flush=True)
        raise SystemExit(1)
