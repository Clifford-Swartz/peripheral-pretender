# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""End-to-end smoke test of the Logic 2 automation API on a simulated device.

Needs Logic 2 running with --automation (ELECTRON_RUN_AS_NODE unset: VS Code's
shell sets it and Logic then runs as plain Node) and `pip install logic2-automation`.
Exercises: connect, device list, digital+analog config, timed capture,
SPI/I2C/Async Serial analyzers, data-table export, raw CSV export, .sal save,
reload of the .sal and a re-export from it.

  python smoke_test.py [--device F4241] [--out DIR]
"""
import argparse
import csv
import os
import sys
import time

from saleae import automation

p = argparse.ArgumentParser()
p.add_argument("--device", default="F4241")  # simulated Logic Pro 16
p.add_argument("--out", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..",
                                             "build", "instruments", "saleae"))
args = p.parse_args()
os.makedirs(args.out, exist_ok=True)

results = []


def check(name, ok, detail=""):
    results.append((name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name} {detail}", flush=True)


def csv_rows(path):
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.reader(f))


with automation.Manager.connect(port=10430) as manager:
    info = manager.get_app_info()
    check("connect", True, f"Logic {info.app_version}, API {info.api_version.major}.{info.api_version.minor}")

    devices = {d.device_id: d for d in manager.get_devices(include_simulation_devices=True)}
    check("device present", args.device in devices, f"{args.device} in {sorted(devices)}")

    # SPI on 0-3, I2C on 4-5, UART on 6; one analog channel to cover that path.
    device_config = automation.LogicDeviceConfiguration(
        enabled_digital_channels=[0, 1, 2, 3, 4, 5, 6],
        enabled_analog_channels=[0],
        # Must be an exact pair from the device's allowed list (the error message lists them).
        digital_sample_rate=50_000_000,
        analog_sample_rate=6_250_000,
        digital_threshold_volts=3.3,
    )
    capture_config = automation.CaptureConfiguration(
        capture_mode=automation.TimedCaptureMode(duration_seconds=1.0))

    t0 = time.time()
    with manager.start_capture(device_id=args.device, device_configuration=device_config,
                               capture_configuration=capture_config) as capture:
        capture.wait()
        check("timed capture", True, f"{time.time() - t0:.1f}s wall")

        analyzers = {}
        try:
            analyzers["spi"] = capture.add_analyzer("SPI", label="spi", settings={
                "MISO": 0, "Clock": 1, "Enable": 2, "MOSI": 3, "Bits per Transfer": "8 Bits per Transfer (Standard)"})
            analyzers["i2c"] = capture.add_analyzer("I2C", label="i2c", settings={"SDA": 4, "SCL": 5})
            analyzers["uart"] = capture.add_analyzer("Async Serial", label="uart", settings={
                "Input Channel": 6, "Bit Rate (Bits/s)": 115200})
            check("add analyzers", True, ", ".join(analyzers))
        except Exception as e:
            check("add analyzers", False, f"{type(e).__name__}: {e}")

        table = os.path.join(args.out, "analyzers.csv")
        try:
            capture.export_data_table(filepath=table, analyzers=list(analyzers.values()))
            rows = csv_rows(table)
            check("export data table", os.path.getsize(table) > 0, f"{len(rows) - 1} decoded rows, header {rows[0] if rows else None}")
        except Exception as e:
            check("export data table", False, f"{type(e).__name__}: {e}")

        raw_dir = os.path.join(args.out, "raw")
        os.makedirs(raw_dir, exist_ok=True)
        try:
            capture.export_raw_data_csv(directory=raw_dir, digital_channels=[0, 1, 2, 3, 4, 5, 6], analog_channels=[0])
            files = {f: os.path.getsize(os.path.join(raw_dir, f)) for f in os.listdir(raw_dir)}
            check("export raw csv", bool(files) and all(files.values()), str(files))
        except Exception as e:
            check("export raw csv", False, f"{type(e).__name__}: {e}")

        sal = os.path.join(args.out, "smoke.sal")
        try:
            capture.save_capture(filepath=sal)
            check("save .sal", os.path.getsize(sal) > 0, f"{os.path.getsize(sal)} bytes")
        except Exception as e:
            check("save .sal", False, f"{type(e).__name__}: {e}")

    # Reload the saved capture and decode it again: this is the offline (no device) path.
    try:
        with manager.load_capture(filepath=sal) as reloaded:
            a = reloaded.add_analyzer("Async Serial", label="uart", settings={"Input Channel": 6, "Bit Rate (Bits/s)": 115200})
            t2 = os.path.join(args.out, "reloaded_uart.csv")
            reloaded.export_data_table(filepath=t2, analyzers=[a])
            check("reload .sal + re-decode", os.path.getsize(t2) > 0, f"{len(csv_rows(t2)) - 1} rows")
    except Exception as e:
        check("reload .sal + re-decode", False, f"{type(e).__name__}: {e}")

failed = [r for r in results if not r[1]]
print(f"\n{len(results) - len(failed)}/{len(results)} passed")
sys.exit(1 if failed else 0)
