# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The owner's example as a board: rotary angle on an OLED, from the chip.

The prototype is the PIC32CM MC00 Curiosity Pro with an OLED C Click on EXT1
and a Rotary R Click on EXT2 (template "mc00-rotary-oled"). This writes the
board that tools/pp_web/product.py makes of it, and runs it through the EDA
core as far as it goes:

    py eda/examples/mc00_rotary_oled/make_board.py           # board.json, report.json
    py eda/examples/mc00_rotary_oled/make_board.py --out DIR # and every output file

Where each thing comes from:

* The parts, their values, nets, sources and part numbers are
  product.convert()'s: the chip's support-circuit record and the two Click
  circuit records (tools/pp_web/clicks/<id>/circuit.json), which cite each
  IC maker's data sheet and MIKROE's schematics part by part. Nothing here
  restates a value.
* Footprints are named by the part library (tools/pp_web/parts.json) and
  product.FOOTPRINTS: KiCad library names, resolved from
  eda/library/kicad-footprints, and one of eda/library/pp-footprints (the
  OLED module's solder tail, drawn from the module's specification).
* A part with no footprint is left off the board and listed in the report:
  the board is then not the whole design, and the report says so.
  The EC12D investigation is in docs/research/ec12d-footprint.json.
* This board's own part, not in any record: a two-pin supply header.
* Placement is by rule, not by hand: the chip and its support circuit where
  the acceptance board (eda/examples/mc00_minimum) has them, each Click's
  circuit in a block of rows beside it. It is a first placement to prove
  the path, not a layout: an LED ring would go round its encoder.

The steps are the acceptance board's (description, ERC, placement, route,
DRC under jlcpcb-2layer-1oz), run one at a time so that a board that does
not route completely still reports how far it got; fabrication files are
made only for a board with every connection routed and no DRC error.
"""
import argparse
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))

from tools import pp_eda, store  # noqa: E402
from tools.pp_web import product  # noqa: E402

NAME = 'MC00 rotary OLED'
BOARD_ID = '6d633030-726f-4c65-8d6f-6c65642d6264'
TEMPLATE = 'mc00-rotary-oled'
# The chip's block: the acceptance board's 44 x 34 mm, spread about the chip
# by this much (this board has thirteen more nets leaving the chip, and they
# need the room between its decoupling capacitors)
SPREAD = float(os.environ.get('PP_SPREAD', '1.0'))
MCU_BLOCK = (2.0, 2.0)
MCU_SIZE = (44.0 * SPREAD, 34.0 * SPREAD)
OLED_AT = (MCU_BLOCK[0] + MCU_SIZE[0] + 4.0, 2.0)
ROTARY_AT = (2.0, MCU_BLOCK[1] + MCU_SIZE[1] + 4.0)
BOARD_MM = (max(OLED_AT[0] + 42.0, 92.0), ROTARY_AT[1] + 28.0)
PROFILE = 'jlcpcb-2layer-1oz'
POWER = ('VDD', 'GND', 'VDDANA', 'VDDCORE', 'EXT1.VCC_15V', 'EXT1.VIN_BOOST', 'EXT1.SW')


def acceptance_places():
    """The acceptance board's hand placement of the chip and its support
    circuit: reference -> (x, y, rotation[, reference text])"""
    spec = importlib.util.spec_from_file_location(
        'mc00_minimum', HERE.parent / 'mc00_minimum' / 'make_board.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.PLACE


def convert():
    templates = {t['id']: t for t in store.templates()}
    src = templates[TEMPLATE]
    proto = json.loads((store.board(src['board']) / 'board.json').read_text(encoding='utf8'))
    adapters = json.loads(store.path('tools/pp_web/adapters.json').read_text(encoding='utf8'))
    return product.convert(proto, src['clicks'], adapters), src


def place(parts, info):
    """A place for every part: {ref: (x, y, rotation)}"""
    at = {}
    ox, oy = MCU_BLOCK
    for ref, (x, y, rot, *_text) in acceptance_places().items():
        at[ref] = (round((x * SPREAD + ox) * 4) / 4, round((y * SPREAD + oy) * 4) / 4, rot)
    by_circuit = {}
    for ref, note in info['parts'].items():
        if note.get('circuit'):
            by_circuit.setdefault(note['circuit'], []).append(ref)
    kinds = {p['ref']: p for p in parts}
    # The OLED C's circuit: the module's tail at the top edge, the rest in rows
    x0, y0 = OLED_AT
    col = row = 0
    for ref in by_circuit.get('ext1', []):
        part = kinds.get(ref)
        if part is None:
            continue
        if part['kind'] == 'module':
            at[ref] = (x0 + 20.0, y0 + 6.0, 0)
            continue
        at[ref] = (x0 + 3.0 + col * 6.0, y0 + 14.0 + row * 4.5, 0)
        col += 1
        if col == 6:
            col, row = 0, row + 1
    # The Rotary R's circuit: each register beside its eight LEDs, every
    # LED under its resistor
    x0, y0 = ROTARY_AT
    rest = []
    for ref in by_circuit.get('ext2', []):
        part, record = kinds.get(ref), info['parts'][ref]['record']
        if part is None:
            continue
        if record in ('u2', 'u3'):
            at[ref] = (x0 + 8.0, y0 + (6.0 if record == 'u2' else 19.0), 0)
        elif record.startswith(('led', 'r')) and record.lstrip('ledr').isdigit() \
                and int(record.lstrip('ledr')) <= 16:
            n = int(record.lstrip('ledr')) - 1
            x = x0 + 18.0 + (n % 8) * 5.0
            y = y0 + (2.0 if n < 8 else 15.0) + (5.0 if record.startswith('led') else 0.0)
            at[ref] = (x, y, 90)
        else:
            rest.append(ref)
    for i, ref in enumerate(rest):
        at[ref] = (x0 + 64.0 + (i % 4) * 6.0, y0 + 3.0 + (i // 4) * 4.5, 0)
    return at


def build():
    made, src = convert()
    info = made['design']
    desc = product.description(made)
    parts = desc['parts']
    supply = max(int(p['ref'][1:]) for p in parts if p['ref'][0] == 'J' and p['ref'][1:].isdigit()) + 1
    parts.append({
        'ref': f'J{supply}', 'value': 'Supply 1x2 2.54mm', 'kind': 'connector',
        'footprint': 'Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical',
        'source': "Not in a record: this board's own part. The supply enters here: "
                  f"{info['rails']['vdd_mv'] / 1000:g} V, the one rail the conversion assumed.",
        'description': 'Supply header: VDD, GND',
        'pins': [{'number': '1', 'net': 'VDD', 'type': 'power_out'},
                 {'number': '2', 'net': 'GND', 'type': 'power_out'}]})
    places = place(parts, info)
    places[f'J{supply}'] = places.pop('J3')       # the acceptance board's supply header
    unplaced = [p['ref'] for p in parts if p['ref'] not in places]
    if unplaced:
        raise SystemExit(f'no place for {unplaced}')
    for part in parts:
        x, y, rot = places[part['ref']]
        part['at'], part['rotation'] = [x, y], rot
    nets = sorted({pin['net'] for part in parts for pin in part['pins'] if pin.get('net')})
    board = {
        'schema': 1, 'name': NAME, 'id': BOARD_ID,
        'notes': [
            'Written by make_board.py; edit that, not this.',
            f"The product design of template {TEMPLATE} ({info['from']['name']} with "
            + ' and '.join(c['name'] for c in info['circuits'].values())
            + '), made by tools/pp_web/product.py convert().',
            *info['decisions'],
            *(f"Not on this board, no footprint: {m['ref']} ({m['what']}). {m['why']}"
              for m in desc['missing']),
            *(f'Not known: {gap}' for gap in info['gaps']),
        ],
        'outline': [[0, 0], [BOARD_MM[0], 0], [BOARD_MM[0], BOARD_MM[1]], [0, BOARD_MM[1]]],
        'thickness': 1.6,
        'net_classes': [
            {'name': 'Default', 'clearance': 0.2, 'track_width': 0.2, 'via_diameter': 0.6, 'via_drill': 0.3},
            {'name': 'Power', 'clearance': 0.2, 'track_width': 0.3, 'via_diameter': 0.6, 'via_drill': 0.3,
             'nets': [n for n in POWER if n in nets]},
        ],
        'parts': parts,
    }
    return board, desc, info


def library():
    """One folder with both libraries: the KiCad originals and this
    project's own footprints"""
    root = Path(tempfile.mkdtemp(prefix='pp_eda_lib_'))
    for source in ('kicad-footprints', 'pp-footprints'):
        for pretty in (ROOT / 'eda' / 'library' / source).glob('*.pretty'):
            shutil.copytree(pretty, root / pretty.name)
    return root


def external_route(design, rules, command):
    """Run a DSN/SES router locally, then check its copper independently."""
    if not isinstance(command, list) or not command or not all(isinstance(a, str) for a in command):
        raise ValueError('router command must be a nonempty JSON array of arguments')
    if not any('{dsn}' in a for a in command) or not any('{ses}' in a for a in command):
        raise ValueError('router command needs {dsn} and {ses} placeholders')
    with tempfile.TemporaryDirectory(prefix='pp-route-') as folder:
        root = Path(folder)
        dsn, ses = root / 'board.dsn', root / 'board.ses'
        dsn.write_text(pp_eda.save_dsn(design), encoding='utf8')
        args = [a.replace('{dsn}', str(dsn)).replace('{ses}', str(ses)) for a in command]
        done = subprocess.run(args, cwd=root, capture_output=True, text=True,
                              encoding='utf8', errors='replace', timeout=600)
        log = (done.stdout + done.stderr).encode('utf8')
        if done.returncode or not ses.is_file():
            raise RuntimeError(f'external router failed ({done.returncode}): {log.decode("utf8")[-4000:]}')
        routed = pp_eda.apply_ses(design, ses.read_text(encoding='utf8'))
        before, after = pp_eda.check(design, rules), pp_eda.check(routed, rules)
        outcome = {'connections': before['unrouted'],
                   'routed': before['unrouted'] - after['unrouted'],
                   'failed': [v['message'] for v in after['violations'] if v['rule'] == 'unconnected'],
                   'passes': None,
                   'tracks': len(routed['board']['tracks']) - len(design['board']['tracks']),
                   'vias': len(routed['board']['vias']) - len(design['board']['vias'])}
        return {'design': routed, 'outcome': outcome}, {
            'router-input.dsn': dsn.read_bytes(), 'router-output.ses': ses.read_bytes(),
            'router.log': log}


def run(board, desc, info, out=None, router_command=None):
    """The pipeline, a step at a time: (report, files)"""
    rules = pp_eda.profile(PROFILE)
    lib = library()
    try:
        made = pp_eda.from_netlist(board, lib)
        design = made['design']
        from tools.pp_eda.project_files import metadata
        labels = json.loads((HERE / 'workflow.json').read_text(encoding='utf8')).get('reference_labels', {})
        design = metadata(design, board, labels)
        steps = [{'step': 'netlist', 'components': len(design['components']), 'nets': len(design['nets']),
                  'issues': made['issues'],
                  'left_out': [{'ref': m['ref'], 'what': m['what']} for m in desc['missing']]}]
        erc = pp_eda.erc(design)
        count = lambda rows, level: sum(1 for r in rows if r['severity'] == level)  # noqa: E731
        steps.append({'step': 'erc', 'errors': count(erc, 'error'), 'warnings': count(erc, 'warning'),
                      'messages': sorted({f"{r['rule']}: {r['message']}" for r in erc
                                          if r['severity'] in ('error', 'warning')})[:20]})
        placed = pp_eda.check(design, rules)
        wrong = [v for v in placed['violations'] if v['severity'] == 'error' and v['rule'] != 'unconnected']
        steps.append({'step': 'placement', 'errors': len(wrong), 'connections_to_route': placed['unrouted'],
                      'messages': sorted({f"{v['rule']}: {v['message']}" for v in wrong})[:20]})
        files = {}
        if not wrong:
            if router_command is not None:
                routed, evidence = external_route(design, rules, router_command)
                files.update(evidence)
            else:
                routed = pp_eda.route(design, rules)
            design, outcome = routed['design'], routed['outcome']
            steps.append({'step': 'route', 'connections': outcome['connections'],
                          'routed': outcome['routed'], 'failed': outcome['failed'], 'passes': outcome['passes'],
                          'tracks': outcome['tracks'], 'vias': outcome['vias']})
            drc = pp_eda.check(design, rules)
            rules_hit = {}
            for v in drc['violations']:
                key = f"{v['severity']} {v['rule']}"
                rules_hit[key] = rules_hit.get(key, 0) + 1
            steps.append({'step': 'drc', 'profile': drc['profile'], 'errors': drc['errors'],
                          'warnings': drc['warnings'], 'unrouted': drc['unrouted'],
                          'skipped': drc.get('skipped', []), 'by_rule': dict(sorted(rules_hit.items()))})
            stem = NAME.replace(' ', '-')
            files[f'{stem}.kicad_pcb'] = pp_eda.save_board(design).encode('utf8')
            files[f'{stem}.kicad_pro'] = pp_eda.save_project(design, rules, f'{stem}.kicad_pro').encode('utf8')
            complete = not outcome['failed'] and not drc['errors'] and not desc['missing']
            if complete:
                for fab in ('jlcpcb',):
                    packet = pp_eda.export(design, fab)
                    verification = packet.pop('verification')
                    steps.append({'step': 'fabrication', 'fab': fab, 'files': sorted(packet),
                                  'orderable': complete, 'verification': verification})
                    files.update(packet)
        report = {'schema': 1, 'name': NAME, 'template': TEMPLATE, 'profile': PROFILE,
                  'board_mm': list(BOARD_MM), 'spread': SPREAD, 'steps': steps,
                  'whole_design': not desc['missing'],
                  'gaps': info['gaps'], 'decisions': info['decisions']}
        if router_command is not None:
            report['router'] = {'type': 'external', 'command': router_command,
                                'sha256': {name: hashlib.sha256(files[name]).hexdigest()
                                           for name in ('router-input.dsn', 'router-output.ses', 'router.log')
                                           if name in files}}
        return report, files
    finally:
        shutil.rmtree(lib, ignore_errors=True)


def kicad_cli():
    """kicad-cli, where there is one: PP_KICAD_CLI, KiCad 10's per-user
    install on Windows, else the PATH"""
    named = os.environ.get('PP_KICAD_CLI')
    if named:
        return named if Path(named).is_file() else None
    local = Path(os.environ.get('LOCALAPPDATA', '')) / 'Programs/KiCad/10.0/bin/kicad-cli.exe'
    return str(local) if local.is_file() else shutil.which('kicad-cli')


def kicad_drc(files):
    """KiCad's own DRC of the board we wrote, with the profile's minimums as
    its constraints: {'violations': {type: count}, 'unconnected': count},
    or None without kicad-cli"""
    cli = kicad_cli()
    stem = NAME.replace(' ', '-')
    if not cli or f'{stem}.kicad_pcb' not in files:
        return None
    folder = Path(tempfile.mkdtemp(prefix='pp_eda_kicad_'))
    try:
        for name in (f'{stem}.kicad_pcb', f'{stem}.kicad_pro'):
            (folder / name).write_bytes(files[name])
        from tools.pp_eda.project_files import library_table
        loaded = pp_eda.load_board(files[f'{stem}.kicad_pcb'].decode('utf8'))['design']
        library_table(folder, loaded, [ROOT / 'eda/library' / p for p in ('kicad-footprints', 'pp-footprints', 'experimental')])
        done = subprocess.run([cli, 'pcb', 'drc', '--format', 'json', '--severity-all', '-o', 'drc.json',
                               f'{stem}.kicad_pcb'], cwd=folder, capture_output=True, text=True)
        if done.returncode:
            raise RuntimeError(f'kicad-cli pcb drc: {done.stdout}{done.stderr}')
        found = json.loads((folder / 'drc.json').read_text(encoding='utf8'))
        kinds = {}
        for v in found['violations']:
            key = f"{v['severity']} {v['type']}"
            kinds[key] = kinds.get(key, 0) + 1
        return {'violations': dict(sorted(kinds.items())), 'unconnected': len(found['unconnected_items'])}
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--out', type=Path, help='also write every output file here')
    ap.add_argument('--router-command', type=Path,
                    help='JSON array of local router arguments, with {dsn}/{ses}; requires --out')
    args = ap.parse_args()
    if args.router_command and not args.out:
        ap.error('--router-command requires --out (the reference report is kept)')
    command = json.loads(args.router_command.read_text(encoding='utf8')) if args.router_command else None
    board, desc, info = build()
    text = json.dumps(board, indent=1, ensure_ascii=True) + '\n'
    (HERE / 'board.json').write_text(text, encoding='ascii', newline='\n')
    report, files = run(board, desc, info, router_command=command)
    report_dir = args.out if args.router_command else HERE
    report_dir.mkdir(parents=True, exist_ok=True)
    (report_dir / 'report.json').write_text(json.dumps(report, indent=1, ensure_ascii=True) + '\n',
                                      encoding='ascii', newline='\n')
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
        for name, data in files.items():
            (args.out / name).write_bytes(data)
    for step in report['steps']:
        print(json.dumps({k: v for k, v in step.items() if k not in ('verification', 'files')})[:600])
    print('kicad-cli pcb drc:', json.dumps(kicad_drc(files)))


if __name__ == '__main__':
    main()
