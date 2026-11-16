"""Run the MC00 Nano reference circuit and compare ADC samples to analytic bounds.

This certifies the stated simulation example only. Physical-board validation
remains pending; no physical hardware is accessed by this command.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import re
from datetime import datetime, timezone

from tools.model_registry import ROOT, coverage

ELF = ROOT / 'firmware/hello/build/pic32cm_mc00_cnano/pwm_rc_adc.elf'
CIRCUIT = ROOT / 'firmware/hello/circuits/pwm_rc_adc.cir'


def analyze(uart):
    if 'PP PWM_RC_ADC v1 ' not in uart:
        raise ValueError('Missing reference firmware identity')
    if not re.search(r'PP:EXIT 0(?:\s|$)', uart):
        raise ValueError('Firmware did not complete successfully')
    rows = [(int(d), int(n), int(c)) for d, n, c in re.findall(
        r'pwm_adc duty=(\d+) sample=(\d+) code=(\d+)', uart)]
    if len(rows) != 120 or {d for d, _, _ in rows} != {25, 50, 75}:
        raise ValueError('Expected exactly 40 samples at each of 25/50/75 percent')
    stages = []
    for duty in (25, 50, 75):
        samples = [(n, code) for d, n, code in rows if d == duty]
        if [n for n, _ in samples] != list(range(40)) or any(not 0 <= c <= 4095 for _, c in samples):
            raise ValueError('Invalid, duplicated or missing ADC samples')
        # Independent steady-state RC envelope, including the existing 40-ohm pad.
        tau = 10040 * 10e-6
        a = math.exp(-.01 * duty / 100 / tau)
        b = math.exp(-.01 * (1 - duty / 100) / tau)
        high = (1 - a) / (1 - a * b)
        low = high * b
        codes = [c for _, c in samples]
        values = [c / 4095 for c in codes]
        tolerance = .005 / 3.3  # 5mV: quantization, solver and residual settling
        if any(v < low - tolerance or v > high + tolerance for v in values):
            raise ValueError(f'{duty}% ADC samples outside analytic RC envelope')
        mean = sum(values) / len(values)
        if abs(mean - duty / 100) > .015:
            raise ValueError(f'{duty}% average outside 1.5% full-scale tolerance')
        if max(codes) - min(codes) < (high - low) * 4095 * .35:
            raise ValueError(f'{duty}% ripple not observed; constant ADC input is insufficient')
        stages.append({'duty_percent': duty, 'samples': len(codes),
                       'mean_volts_at_3v3': mean * 3.3,
                       'observed_code_range': [min(codes), max(codes)],
                       'analytic_voltage_envelope': [low * 3.3, high * 3.3]})
    return stages


def main():
    from tools.pp import RunOptions, run
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--qemu')
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--record', action='store_true', help='Record scoped simulation evidence in the model registry')
    p.add_argument('--require-silicon', action='store_true', help='Fail until physical validation is implemented and recorded')
    args = p.parse_args()
    report = {'schema_version': 1, 'example': 'mc00-nano-pwm-rc-adc',
              'created_utc': datetime.now(timezone.utc).isoformat(),
              'simulation': 'failed', 'physical_validation': 'pending',
              'limitations': ['40 ohm pad, ideal R/C, nominal 3.3V, no ADC input loading/noise/PVT qualification.',
                              'PWM frequency and duty are indirectly checked through ADC response; pin-timing qualification remains separate.'],
              'coverage': coverage(board='ev10n93a')}
    try:
        result = run(RunOptions(elf=ELF, machine='pic32cm-mc00-cnano',
                               qemu=args.qemu, timeout_s=120, circuit=CIRCUIT))
        report['uart'] = result.uart
        report['analog'] = result.analog
        if result.exit_code != 0 or not result.analog or result.analog.get('errors'):
            raise ValueError('Firmware or analog solver failed')
        report['model_backlog'] = result.unimplemented_summary
        report['runtime'] = {'machine': result.machine, 'command': result.command,
                             'duration_s': result.duration_s,
                             'qemu_sha256': hashlib.sha256(Path(result.command[0]).read_bytes()).hexdigest()}
        counts = result.unimplemented_summary.get('counts', {})
        if counts.get('unimp', 0) or counts.get('guest_error', 0):
            raise ValueError('Unimplemented or guest-error accesses occurred')
        report['stages'] = analyze(result.uart)
        report['simulation'] = 'passed'
        report['inputs'] = {path.relative_to(ROOT).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
                            for path in (ELF, CIRCUIT, ROOT/'firmware/hello/tests/pwm_rc_adc.c',
                                         Path(__file__), ROOT/'models/registry.json',
                                         ROOT/'tools/pp_analog/host.py', ROOT/'tools/pp_analog/circuit.py',
                                         ROOT/'devices/pic32cm1216mc00032.json')}
    except Exception as error:
        report['error'] = str(error)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    if args.record:
        path = ROOT / 'models/evidence/mc00-nano-pwm-rc-adc.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        record = {k: v for k, v in report.items() if k not in ('coverage', 'uart')}
        path.write_text(json.dumps(record, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({k: report[k] for k in ('simulation', 'physical_validation')}))
    return 0 if report['simulation'] == 'passed' and not args.require_silicon else 1


if __name__ == '__main__':
    raise SystemExit(main())
