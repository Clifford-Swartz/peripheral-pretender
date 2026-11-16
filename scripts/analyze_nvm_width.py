"""Compare every frozen C0 NVM page-buffer observation; completion alone is not parity."""
import argparse
import base64
import collections
import hashlib
import itertools
import json
from pathlib import Path
import re


BANNER = 'PP nvmwidth: PIC32CM5164JH01048 on PIC32CM JH01 Curiosity Nano+ Touch (EV29G58A)'
IDENTITY = 'device-fixture: DID=0x11060202 mask=0xFFFFFFFF revision=2'
COMPLETE = 'nvmwidth: 6016 lane snapshots complete; observed behavior only'
MATRIX = tuple(itertools.product(range(2), range(4), range(4), (1, 2, 4)))
FIELDS = ('faults', 'status', 'flags', 'addr', 'lo', 'hi')


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def parse_stream(serial):
    raw = base64.b64decode(serial['raw_base64'], validate=True)
    text = serial['text']
    normalized = raw.decode('utf8').replace('\r\n', '\n').replace('\r', '\n')
    checks = serial.get('checks', {})
    if (len(raw) > 262144 or len(raw) != serial['bytes'] or
            hashlib.sha256(raw).hexdigest() != serial['raw_sha256'] or
            normalized != serial.get('startup_text', '') + text or not text.endswith('\n')):
        raise ValueError('Raw width transcript integrity or capture bound failed')
    if (serial['reason'] != 'complete' or serial.get('synchronized') is not True or
            checks.get('passed') is not True or type(checks.get('firmware_exit_code')) is not int or
            checks['firmware_exit_code'] != 0):
        raise ValueError('Width capture did not complete with verified exit0')
    # The recipe has no start-line filtering. Reject hidden startup evidence.
    if serial.get('startup_text'):
        raise ValueError('Unexpected width startup transcript')
    lines = text.splitlines()
    if lines[:3] != [BANNER, IDENTITY, ' param=0x08032000 ecc-enabled=0x0000']:
        raise ValueError('Missing exact-C0 width identity/ECC/geometry preconditions')
    if len(lines) != 3 + 2 * len(MATRIX) + 3:
        raise ValueError('Missing, duplicate or extra width transcript lines')
    rows = []
    groups = []
    for index, ident in enumerate(MATRIX):
        header, data = lines[3 + index * 2:5 + index * 2]
        match = re.fullmatch(r'width-group array=(\d+) page=(\d+) cache=(\d+) width=(\d+) count=(\d+) faults=(\d+) controls=(\d+)', header)
        if not match:
            raise ValueError('Malformed width group')
        array, page, cache, width, count, faults, controls = map(int, match.groups())
        if (array, page, cache, width) != ident or count != 65 - width or controls:
            raise ValueError('Incomplete/reordered width matrix or failed controls')
        if not re.fullmatch(r'width-data [0-9A-Fa-f]{' + str(count * 32) + '}', data):
            raise ValueError('Malformed or truncated width records')
        packet = data[len('width-data '):]
        observed_faults = 0
        for offset in range(count):
            record = packet[offset * 32:(offset + 1) * 32]
            values = [int(record[a:b], 16) for a, b in ((0, 2), (2, 6), (6, 8), (8, 16), (16, 24), (24, 32))]
            if values[0] > 1:
                raise ValueError('More than one recovered fault per width store')
            observed_faults += values[0]
            rows.append(dict(array=array, page=page, cache=cache, width=width, offset=offset, **dict(zip(FIELDS, values))))
        if observed_faults != faults:
            raise ValueError('Width group fault count contradicts records')
        groups.append(dict(array=array, page=page, cache=cache, width=width, count=count, faults=faults))
    if lines[-3:] != [' control-restore-errors=0x0000 observations=0x1780 groups=0x0060', COMPLETE, 'PP:EXIT 0']:
        raise ValueError('Missing width restore/count/exit controls')
    assert len(rows) == 6016
    return dict(rows=rows, groups=groups,
                observations_sha256=hashlib.sha256(json.dumps(rows, sort_keys=True, separators=(',', ':')).encode()).hexdigest())


def compare(physical, simulated):
    differences = []
    field_counts = collections.Counter()
    group_counts = collections.Counter()
    mismatch_count = 0
    for actual, model in zip(physical['rows'], simulated['rows'], strict=True):
        ident = tuple(actual[k] for k in ('array', 'page', 'cache', 'width', 'offset'))
        if ident != tuple(model[k] for k in ('array', 'page', 'cache', 'width', 'offset')):
            raise ValueError('Width observation identities disagree')
        changed = [field for field in FIELDS if actual[field] != model[field]]
        if changed:
            mismatch_count += 1
            field_counts.update(changed)
            group_counts[ident[:4]] += 1
            if len(differences) < 32:
                differences.append(dict(identity=list(ident), fields=changed,
                                        hardware={k:actual[k] for k in FIELDS}, renode={k:model[k] for k in FIELDS}))
    groups = []
    for actual, model in zip(physical['groups'], simulated['groups'], strict=True):
        ident = tuple(actual[k] for k in ('array', 'page', 'cache', 'width'))
        groups.append({**actual, 'renode_faults':model['faults'], 'mismatches':group_counts[ident]})
    return dict(records_compared=6016, mismatches=mismatch_count, field_mismatches=dict(field_counts),
                groups=groups, first_differences=differences, differences_truncated=mismatch_count > len(differences))


def analyze(path, frozen=None):
    path = Path(path)
    if path.stat().st_size > 8 * 1024 * 1024:
        raise ValueError('Width paired report exceeds8MiB')
    report = json.loads(path.read_text('utf8'))
    plan, simulation = report['plan'], report['simulation']
    if (plan['target']['device'].lower() != 'pic32cm5164jh01048' or
            plan['simulation']['board'] != 'ev29g58a' or plan['simulation']['engine'] != 'renode' or
            type(plan['simulation']['revision']) is not int or plan['simulation']['revision'] != 2 or
            'nvm_timing_profile' in plan['simulation'] or plan['serial'].get('max_bytes') != 262144 or
            not plan['target']['serial'] or plan['serial']['usb_serial'] != plan['target']['serial']):
        raise ValueError('Requires an exact C0 default-profile bound-capture pair')
    firmware = sha(report['programmed_file'])
    if (firmware != report['firmware_sha256'] or firmware != simulation['firmware_sha256'] or
            report['comparison']['same_elf'] is not True):
        raise ValueError('Width pair does not use an unchanged same ELF')
    if frozen:
        prereg = json.loads(Path(frozen).read_text('utf8'))
        if (firmware != prereg['elf']['sha256'] or plan['target']['serial'] != prereg['probe_serial'] or
                sha(prereg['elf']['path']) != firmware or sha(prereg['source']['path']) != prereg['source']['sha256']):
            raise ValueError('Width pair changed after collection scope was frozen')
    guard = report['recovery_state'].get('process_guard', {})
    if (report['debugger_disconnected'] is not True or report['recovery_state']['state'] != 'idle' or
            guard.get('cleanup_verified_by') != 'empty-kernel-job' or guard.get('observed_processes') != 0 or
            guard.get('stopped') is not True or guard.get('active')):
        raise ValueError('Width probe/job release is unverified')
    if (report['hardware_status'] != 'passed' or report['status'] not in {'passed','diverged'} or
            type(simulation['runner']['exit_code']) is not int or simulation['runner']['exit_code'] != 0 or
            simulation['runner'].get('diagnostics', {}).get('available') is not True or simulation['coverage']['gaps']):
        raise ValueError('Width observation completion or simulator diagnostic coverage failed')
    physical, simulated = parse_stream(report['serial']), parse_stream(simulation['serial'])
    result = compare(physical, simulated)
    if plan.get('comparison', {}).get('uart') == 'normalized-bytes':
        uart = report['comparison'].get('uart_comparison', {})
        if (uart.get('available') is not True or uart.get('equal') is not (result['mismatches'] == 0) or
                report['status'] != ('diverged' if result['mismatches'] else 'passed')):
            raise ValueError('Production strict UART result contradicts the full matrix')
    return dict(schema_version=1, analysis_integrity_verified=True, board='ev29g58a', device='pic32cm5164jh01048', revision=2,
                probe_serial=plan['target']['serial'], firmware_sha256=firmware,
                report=dict(path=str(path.resolve()), sha256=sha(path)),
                status='diverged' if result['mismatches'] else 'agreed',
                scope='6016 ECC-enabled page-buffer fault/side-effect observations; no page programming, timing, PVT or full NVMCTRL qualification.',
                hardware_observations_sha256=physical['observations_sha256'], renode_observations_sha256=simulated['observations_sha256'],
                comparison=result, whole_board_qualified=False, electrical_qualified=False)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('report', type=Path)
    ap.add_argument('--frozen', type=Path)
    ap.add_argument('--output', type=Path, required=True)
    args = ap.parse_args()
    result = analyze(args.report, args.frozen)
    with args.output.open('x', encoding='utf8') as f:
        json.dump(result, f, indent=2)
        f.write('\n')
    print(json.dumps(dict(output=str(args.output), status=result['status'], records=result['comparison']['records_compared'], mismatches=result['comparison']['mismatches'], fields=result['comparison']['field_mismatches'])))


if __name__ == '__main__':
    main()
