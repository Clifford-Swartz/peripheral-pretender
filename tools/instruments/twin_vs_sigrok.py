# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Cross-check a Peripheral Pretender twin's UART against sigrok.

Runs firmware on the twin with the event recorder writing to a file, then
compares two independent views of the same transmission:
  model:  the UART_TX records the USART model emitted (bytes it sent)
  pins:   the TX pad's edges, written to a VCD and decoded by sigrok-cli
They must agree byte for byte. The TX pad is probed
(-global pp-trace.probe=<pad>), so the USART draws each frame on it bit by
bit and the recorder sends every edge (docs/research/twin-vs-instruments.md,
findings 2 and 3). A pp-qemu without probes rejects the option.

  py tools/instruments/twin_vs_sigrok.py ELF [--seconds 5] [--pad PC0] [--usart usart1] [--baud 9600]

Needs pp-qemu's AVR build (PP_QEMU_AVR, as tools.pp.qemu finds it; the Arm
build for an Arm --machine) and
sigrok-cli (SIGROK_CLI, default ~/tools/sigrok-cli/sigrok-cli.exe).
"""
import argparse
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

PP = Path(__file__).resolve().parents[2]     # the repository root
SIGROK = Path(os.environ.get("SIGROK_CLI", Path.home() / "tools" / "sigrok-cli" / "sigrok-cli.exe"))
sys.path.insert(0, str(PP))
from tools.pp import kits, trace  # noqa: E402
from tools.pp.qemu import find_qemu, machine_target, qemu_env  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("elf")
ap.add_argument("--machine", default="avr64ea48-cnano")
ap.add_argument("--seconds", type=float, default=5.0, help="wall time to let it run")
ap.add_argument("--pad", default="PC0", help="the UART TX pad")
ap.add_argument("--usart", default="usart1", help="the recorder's name for the UART")
ap.add_argument("--baud", type=int, default=9600)
ap.add_argument("--out", default=str(PP / "build" / "instruments" / "twin"))
args = ap.parse_args()
out = Path(args.out)
out.mkdir(parents=True, exist_ok=True)

# 1. Run the twin; recorder and VCOM go to files (file chardevs don't wait)
rec_file, vcom_file = out / "trace.bin", out / "vcom.txt"
for f in (rec_file, vcom_file):
    f.unlink(missing_ok=True)
qemu = find_qemu(target=machine_target(args.machine))
cmd = [str(qemu), "-M", kits.expand(args.machine + ",trace=pptrace"),
       "-kernel", args.elf, "-display", "none", "-monitor", "none",
       "-icount", "shift=auto,sleep=on",
       "-global", f"pp-trace.probe={args.pad}",
       "-chardev", f"file,id=pptrace,path={rec_file}",
       "-chardev", f"file,id=vcom,path={vcom_file}", "-serial", "chardev:vcom"]
proc = subprocess.Popen(cmd, env=qemu_env(), stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
time.sleep(args.seconds)
proc.kill()
_, err = proc.communicate()
if not rec_file.exists() or rec_file.stat().st_size == 0:
    sys.exit(f"no recorder output; qemu said: {err.decode(errors='replace')[-800:]}")

# 2. Parse: model bytes and pad edges
store = trace.Store()
store.feed(rec_file.read_bytes())
w = store.window(store.start, store.now)
src = store.source(args.usart)
if src is None:
    sys.exit(f"no source {args.usart!r}; the recorder names {sorted(store.names.values())}")
model = bytes(r[3] & 0xFF for r in w.of(src, (trace.UART_TX,)))
pin = store.pad_number(args.pad)
pads = trace.pad_trace(w, [pin])[store.pad_name(pin)]
print(f"twin ran {store.now / 1e9:.3f} s virtual; {len(model)} bytes from the model; "
      f"{len(pads['edges'])} edges on {args.pad}; busy spans {len(pads['busy'])}; lost records {store.lost}")
if pads["busy"]:
    print("WARNING: the recorder summarised this pad (more than 64 edges/ms): edges are incomplete")

# 3. VCD at 1 us resolution (a 9600-baud bit is 104 us); sigrok expands it to samples
vcd = out / "uart_tx.vcd"
level = pads["level"] if pads["level"] is not None else 1
with open(vcd, "w") as f:
    f.write("$timescale 1 us $end\n$scope module twin $end\n$var wire 1 ! tx $end\n"
            "$upscope $end\n$enddefinitions $end\n")
    f.write(f"#0\n{level}!\n")
    last_t = 0
    for t_ns, v in pads["edges"]:
        t_us = max(last_t + 1, round(t_ns / 1000))
        f.write(f"#{t_us}\n{v}!\n")
        last_t = t_us
    f.write(f"#{round(store.now / 1000)}\n")

# 4. Decode with sigrok
res = subprocess.run([str(SIGROK), "-I", "vcd", "-i", str(vcd),
                      "-P", f"uart:rx=tx:baudrate={args.baud}", "-A", "uart=rx-data"],
                     capture_output=True, text=True)
decoded = bytes(int(line.split(":")[1].strip(), 16) for line in res.stdout.splitlines()
                if line.startswith("uart") and ":" in line)
(out / "sigrok.txt").write_text(res.stdout + res.stderr)


def show(b):
    return b.decode("ascii", errors="replace").replace("\r", "\\r").replace("\n", "\\n")


print(f"model : {len(model):4d} bytes  {show(model)[:120]}")
print(f"sigrok: {len(decoded):4d} bytes  {show(decoded)[:120]}")
# The capture may stop mid-character: compare what both saw completely
n = min(len(model), len(decoded))
match = n > 0 and model[:n] == decoded[:n] and abs(len(model) - len(decoded)) <= 1
if not match:
    diff = next((i for i in range(n) if model[i] != decoded[i]), n)
    print(f"first difference at byte {diff}: model {model[diff:diff + 8]!r} sigrok {decoded[diff:diff + 8]!r}")
print("MATCH" if match else "MISMATCH")
sys.exit(0 if match else 1)
