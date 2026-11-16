"""Generate the isolated EC12D mechanical candidate; never assign it to production."""
import json
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / 'docs/research/ec12d-footprint.json'
OUTPUT = ROOT / 'eda/library/experimental/PP_Encoder.pretty/EC12D1564402_DRAFT.kicad_mod'


def generate(spec):
    holes = spec['signal_holes']
    text = ['(footprint "EC12D1564402_DRAFT"',
            ' (version 20260206) (generator "pp_eda") (layer "F.Cu")',
            ' (descr "DRAFT - Alps Alpine EC12D Series update 2510 drawing No.1. Manufacturer mounting-face coordinates; orientation and physical fit NOT qualified. Rectangular frame openings require milled internal corners; fabricator and part fit must be checked. Pads 1.8 mm chosen by PP, drill 1.05 mm from drawing. Not released.")',
            ' (attr through_hole)',
            ' (property "Reference" "REF**" (at 0 -9 0) (layer "F.SilkS") (effects (font (size 1 1) (thickness 0.15))))',
            ' (property "Value" "EC12D1564402 DRAFT" (at 0 8 0) (layer "F.Fab") (effects (font (size 1 1) (thickness 0.15))))']
    for pin, (x, y) in holes['positions'].items():
        text.append(f' (pad "{pin}" thru_hole circle (at {x:g} {y:g}) (size 1.8 1.8) (drill {holes["diameter"]:g}) (layers "*.Cu" "*.Mask"))')
    w, h = spec['mounting_holes']['size']
    for x, y in spec['mounting_holes']['centres']:
        text.append(f' (fp_rect (start {x-w/2:g} {y-h/2:g}) (end {x+w/2:g} {y+h/2:g}) (stroke (width 0.05) (type default)) (fill none) (layer "Edge.Cuts"))')
    text.append(')')
    return '\n'.join(text) + '\n'


def coupon(out, command=None):
    from tools import pp_eda
    out.mkdir(parents=True, exist_ok=True)
    board = {'schema': 1, 'name': 'EC12D mechanical coupon DRAFT',
             'outline': [[0, 0], [30, 0], [30, 30], [0, 30]],
             'parts': [{'ref': 'SW2', 'value': 'EC12D1564402', 'kind': 'encoder',
                        'footprint': 'PP_Encoder:EC12D1564402_DRAFT', 'at': [15, 15], 'rotation': 90,
                        'pins': [{'number': p, 'net': 'TEST_AC' if p in 'AC' else 'TEST_' + p} for p in 'ABCDE']}]}
    design = pp_eda.from_netlist(board, ROOT / 'eda/library/experimental')['design']
    (out / 'EC12D-DRAFT.kicad_pcb').write_text(pp_eda.save_board(design), encoding='utf8')
    (out / 'EC12D-DRAFT.kicad_pro').write_text(pp_eda.save_project(design, pp_eda.profile('jlcpcb-2layer-1oz'), 'EC12D-DRAFT.kicad_pro'), encoding='utf8')
    # Read-back is software verification, never a declaration of physical fit.
    verify = pp_eda.gerbers(design)['verification']
    (out / 'geometry-verification.json').write_text(json.dumps({'qualified': False, 'reason': 'Orientation, tab fit and milling process unqualified', 'cam_readback': verify}, indent=2) + '\n', encoding='utf8')
    (out / 'EC12D-DRAFT.dsn').write_text(pp_eda.save_dsn(design), encoding='utf8')
    if command:
        from eda.examples.mc00_rotary_oled.make_board import external_route, kicad_cli
        import subprocess
        rules = pp_eda.profile('jlcpcb-2layer-1oz')
        routed, evidence = external_route(design, rules, command)
        design = routed['design']
        for name, data in evidence.items():
            (out / name).write_bytes(data)
        stem = 'EC12D-DRAFT-routed'
        pcb_path = out / (stem + '.kicad_pcb')
        pcb_path.write_text(pp_eda.save_board(design), encoding='utf8')
        (out / (stem + '.kicad_pro')).write_text(pp_eda.save_project(design, rules, stem + '.kicad_pro'), encoding='utf8')
        native = pp_eda.check(design, rules)
        independent = None
        cli = kicad_cli()
        if cli:
            report_path = out / 'kicad-drc.json'
            subprocess.run([cli, 'pcb', 'drc', '--format', 'json', '--severity-all', '-o', str(report_path.resolve()), str(pcb_path.resolve())], check=True, capture_output=True, timeout=180)
            independent = json.loads(report_path.read_text(encoding='utf8'))
        (out / 'route-verification.json').write_text(json.dumps({'qualified': False, 'outcome': routed['outcome'], 'native_drc': native,
             'kicad_drc': independent, 'remaining': ['mounting-face orientation', 'physical tab fit', 'milling internal corner radius']}, indent=2) + '\n', encoding='utf8')
        if routed['outcome']['failed'] or native['errors'] or (independent and (independent['unconnected_items'] or any(v['severity'] == 'error' for v in independent['violations']))):
            raise ValueError('Encoder coupon did not pass software checks; inspect route-verification.json')
    return design


def build():
    """Expected full draft circuit and deterministic encoder/LED-ring placement."""
    import math
    from tools.pp_web import product
    from eda.examples.mc00_rotary_oled import make_board as recipe
    base, _, info = recipe.build()
    made, _ = recipe.convert()
    made['design']['parts']['SW2']['footprint'] = 'PP_Encoder:EC12D1564402_DRAFT'
    desc = product.description(made)
    assert not desc['missing'], desc['missing']
    prior = {p['ref']: p for p in base['parts']}
    board = dict(base)
    board['name'] += ' - EXPERIMENTAL encoder and LED ring'
    board['outline'] = [[0, 0], [92, 0], [92, 72], [0, 72]]
    board['parts'] = desc['parts'] + [p for p in base['parts'] if p['ref'] not in {c['ref'] for c in desc['parts']}]
    for part in board['parts']:
        ref = part['ref']
        if ref in prior:
            part.update(at=prior[ref]['at'], rotation=prior[ref]['rotation'])
        if ref == 'SW2':
            part.update(at=[40, 51], rotation=0)
        record = info['parts'].get(ref, {}).get('record', '')
        circuit = info['parts'].get(ref, {}).get('circuit')
        if circuit == 'ext2' and record.startswith(('led', 'r')) and record.lstrip('ledr').isdigit() and 1 <= int(record.lstrip('ledr')) <= 16:
            n = int(record.lstrip('ledr')) - 1
            theta = -math.pi / 2 + n * math.tau / 16
            radius = 12 if record.startswith('led') else 16
            part.update(at=[round(40 + radius * math.cos(theta), 3), round(51 + radius * math.sin(theta), 3)], rotation=round(-math.degrees(theta), 3))
    board['notes'] = ['EXPERIMENTAL: EC12D orientation, tab fit, milling corner radius and OLED mechanics are unqualified. Do not fabricate.', *base['notes'][:3]]
    return board, desc, info


def library():
    import shutil
    from eda.examples.mc00_rotary_oled import make_board as recipe
    root = recipe.library()
    shutil.copytree(ROOT / 'eda/library/experimental/PP_Encoder.pretty', root / 'PP_Encoder.pretty')
    return root


def kicad_cli():
    from eda.examples.mc00_rotary_oled.make_board import kicad_cli as locate
    return locate()


def product_candidate(out, command, reuse_session=None):
    """Full electrical draft with experimental encoder; never a production promotion."""
    import shutil
    from tools import pp_eda
    from tools.pp_eda.review import compare, repair_hole_clearance
    from eda.examples.mc00_rotary_oled import make_board as recipe
    out.mkdir(parents=True, exist_ok=True)
    (out / 'review.json').write_text(json.dumps({'qualified': False, 'software_checks_passed': False, 'status': 'building-or-interrupted'}) + '\n', encoding='utf8')
    board, desc, info = build()
    (out / 'expected-board.json').write_text(json.dumps(board, indent=2) + '\n', encoding='utf8')
    lib = recipe.library()
    try:
        shutil.copytree(ROOT / 'eda/library/experimental/PP_Encoder.pretty', lib / 'PP_Encoder.pretty')
        native = pp_eda.from_netlist(board, lib)
        if native['issues']:
            raise ValueError(str(native['issues']))
        design = native['design']
        from tools.pp_eda.project_files import metadata, library_table
        config = json.loads((ROOT / 'eda/examples/mc00_rotary_oled/workflow-experimental.json').read_text(encoding='utf8'))
        design = metadata(design, board, config.get('reference_labels'))
        library_table(out, design, [ROOT / folder for folder in config['libraries']])
        rules = pp_eda.profile(recipe.PROFILE)
        placed = pp_eda.check(design, rules)
        wrong = [v for v in placed['violations'] if v['severity'] == 'error' and v['rule'] != 'unconnected']
        if wrong:
            raise ValueError('Draft placement needs work: ' + json.dumps(wrong))
        outcome = None
        if reuse_session:
            current_dsn = pp_eda.save_dsn(design).encode('utf8')
            previous_dsn = (reuse_session / 'router-input.dsn').read_bytes()
            if previous_dsn.replace(b'\r\n', b'\n') != current_dsn.replace(b'\r\n', b'\n'):
                raise ValueError('Saved router session belongs to different geometry or nets; reroute explicitly.')
            imported = pp_eda.apply_ses(design, (reuse_session / 'router-output.ses').read_text(encoding='utf8'))
            after = pp_eda.check(imported, rules)
            outcome = {'connections': placed['unrouted'], 'routed': placed['unrouted'] - after['unrouted'],
                       'failed': [v['message'] for v in after['violations'] if v['rule'] == 'unconnected'],
                       'tracks': len(imported['board']['tracks']), 'vias': len(imported['board']['vias'])}
            design = imported
            if reuse_session.resolve() != out.resolve():
                for name in ('router-input.dsn', 'router-output.ses', 'router.log'):
                    shutil.copy2(reuse_session / name, out / name)
        elif command:
            routed, evidence = recipe.external_route(design, rules, command)
            design, outcome = routed['design'], routed['outcome']
            for name, data in evidence.items():
                (out / name).write_bytes(data)
        repair = repair_hole_clearance(design, rules)
        design = repair['design']
        drc = pp_eda.check(design, rules)
        stem = 'MC00-rotary-OLED-EXPERIMENTAL'
        pcb_path = out / (stem + '.kicad_pcb')
        pcb_path.write_text(pp_eda.save_board(design), encoding='utf8')
        project_text = pp_eda.save_project(design, rules, stem + '.kicad_pro')
        (out / (stem + '.kicad_pro')).write_text(project_text, encoding='utf8')
        again = pp_eda.load_board(pcb_path.read_text(encoding='utf8'), project_text)
        comparison = compare(board, again['design'])
        independent = None
        cli = recipe.kicad_cli()
        if cli:
            import subprocess
            report_path = out / 'kicad-drc.json'
            subprocess.run([cli, 'pcb', 'drc', '--format', 'json', '--severity-all', '-o', str(report_path.resolve()), str(pcb_path.resolve())], check=True, capture_output=True, timeout=180)
            independent = json.loads(report_path.read_text(encoding='utf8'))
        software_ok = bool(outcome is not None and not outcome['failed'] and not drc['errors'] and not drc['unrouted'] and comparison['complete_circuit'] and independent is not None and not independent['unconnected_items'] and not any(v['severity'] == 'error' for v in independent['violations']))
        report = {'qualified': False, 'software_checks_passed': software_ok, 'routing_reused': bool(reuse_session), 'status': 'complete', 'fabrication_files_written': False,
                  'remaining': ['EC12D mounting-face orientation and physical tab fit', 'milling internal corner radius', 'OLED tail and module mechanical fit', *info['gaps']],
                  'comparison': comparison, 'placement': placed, 'routing': outcome, 'local_repair': repair['report'], 'native_drc': drc,
                  'kicad_drc': independent, 'cam_readback': pp_eda.gerbers(design)['verification']}
        (out / 'review.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf8')
        print('Experimental product:', len(design['components']), 'components;', outcome, '; native errors', drc['errors'])
        if (command or reuse_session) and not software_ok:
            raise ValueError('Full draft did not pass every software gate; inspect review.json')
        return report
    finally:
        shutil.rmtree(lib)


if __name__ == '__main__':
    import argparse, sys
    sys.path.insert(0, str(ROOT))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--coupon', type=Path, help='also write an isolated review coupon and software verification')
    parser.add_argument('--product-board', type=Path, help='also write a full experimental encoder/LED-ring layout')
    parser.add_argument('--reuse-session', type=Path, help='reuse an existing product routing session only if its DSN exactly matches')
    parser.add_argument('--router-command', type=Path, help='optional JSON command array; requires --coupon')
    args = parser.parse_args()
    if args.reuse_session and (not args.product_board or args.router_command):
        parser.error('--reuse-session requires --product-board and cannot be combined with --router-command')
    if args.router_command and not (args.coupon or args.product_board):
        parser.error('--router-command requires --coupon or --product-board')
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(generate(json.loads(SPEC.read_text(encoding='utf8'))), encoding='utf8')
    print(OUTPUT)
    if args.coupon:
        coupon(args.coupon, json.loads(args.router_command.read_text(encoding='utf8')) if args.router_command else None)

    if args.product_board:
        product_candidate(args.product_board, json.loads(args.router_command.read_text(encoding='utf8')) if args.router_command else None, args.reuse_session)
