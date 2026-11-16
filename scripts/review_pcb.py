"""Recheck an existing routed PCB against its circuit recipe. Does not alter the board.

py scripts/review_pcb.py --config eda/examples/mc00_rotary_oled/workflow.json
Exit 0: all implemented gates pass; 2: a review gate blocks release; 1: tool/input failure.
"""
import argparse
import hashlib
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import pp_eda
from tools.pp_eda.review import compare


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(config_path, board_path=None, out=None):
    target = out or ROOT / 'build' / 'pcb-review'
    target.mkdir(parents=True, exist_ok=True)
    (target / 'review.json').write_text(json.dumps({'schema': 1, 'ready': False, 'status': 'review-in-progress-or-interrupted'}) + '\n', encoding='utf8')
    config = json.loads(config_path.read_text(encoding='utf-8-sig'))
    if config.get('schema') != 1:
        raise ValueError('Unsupported workflow schema')
    generator = ROOT / config['generator']
    spec = importlib.util.spec_from_file_location('pcb_recipe', generator)
    recipe = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(recipe)
    expected, description, info = recipe.build()
    path = board_path or ROOT / config['board']
    source = path.read_text(encoding='utf8')
    project_path = path.with_suffix('.kicad_pro')
    project = project_path.read_text(encoding='utf8') if project_path.exists() else None
    loaded = pp_eda.load_board(source, project)
    design = loaded['design']
    comparison = compare(expected, design, description['missing'])
    rules = pp_eda.profile(config['profile'])
    drc = pp_eda.check(design, rules)
    inputs = {str(config_path.resolve()): digest(config_path), str(path.resolve()): digest(path), config['generator']: digest(generator),
              'circuit_description': hashlib.sha256(json.dumps(expected, sort_keys=True).encode()).hexdigest(),
              'profile': hashlib.sha256(json.dumps(rules, sort_keys=True).encode()).hexdigest()}
    for tool_source in ('scripts/review_pcb.py', 'tools/pp_eda/review.py'):
        inputs[tool_source] = digest(ROOT / tool_source)
    native_binary = getattr(pp_eda._native, '__file__', None)
    if native_binary:
        inputs['native_binary'] = digest(Path(native_binary))
    if project_path.exists():
        inputs[str(project_path.resolve())] = digest(project_path)
    # Every footprint used is pinned by content, rather than just its library name.
    footprint_files = {}
    geometry = []
    with _library(recipe) as lib:
        generated = pp_eda.from_netlist(expected, lib)
        expected_native = generated['design']
    erc = pp_eda.erc(expected_native)
    def copper_geometry(fp):
        keys = ('number', 'kind', 'shape', 'at', 'rotation', 'size', 'layers', 'drill', 'roundrect_ppm')
        pads = sorted([{k: p[k] for k in keys if k in p} for p in fp.get('pads', [])], key=lambda p: json.dumps(p, sort_keys=True))
        graphics = sorted([{k: v for k, v in g.items() if k not in ('uuid', 'unknown')} for g in fp.get('graphics', []) if g['layer'] == 'Edge.Cuts' or g['layer'].endswith('CrtYd')], key=lambda g: json.dumps(g, sort_keys=True))
        return {'pads': pads, 'mechanical_graphics': graphics}
    expected_by = {c['reference']: c for c in expected_native['components']}
    for c in design['components']:
        fp = c.get('footprint') or {}
        name = fp.get('name', '')
        if ':' not in name:
            continue
        library, leaf = name.split(':', 1)
        candidates = [ROOT / folder / (library + '.pretty') / (leaf + '.kicad_mod') for folder in config['libraries']]
        found = next((f for f in candidates if f.is_file()), None)
        if found:
            footprint_files[str(found.relative_to(ROOT)).replace('\\', '/')] = digest(found)
        else:
            geometry.append({'reference': c['reference'], 'kind': 'library-footprint-missing', 'footprint': name})
        known = expected_by.get(c['reference'])
        if known and copper_geometry(fp) != copper_geometry(known.get('footprint') or {}):
            geometry.append({'reference': c['reference'], 'kind': 'pad-geometry-drift'})
    inputs.update(footprint_files)
    for evidence in config.get('evidence', []):
        inputs[evidence] = digest(ROOT / evidence)
    cli = recipe.kicad_cli()
    kicad = None
    if cli:
        result_path = target / 'kicad-drc.json'
        result = subprocess.run([cli, 'pcb', 'drc', '--format', 'json', '--severity-all', '-o', str(result_path.resolve()), str(path.resolve())], capture_output=True, text=True, timeout=180)
        if result.returncode:
            raise RuntimeError('KiCad DRC failed: ' + result.stdout + result.stderr)
        raw = json.loads(result_path.read_text(encoding='utf8'))
        kicad = {'errors': sum(v['severity'] == 'error' for v in raw['violations']),
                 'warnings': sum(v['severity'] == 'warning' for v in raw['violations']),
                 'unconnected': len(raw['unconnected_items']),
                 'version': subprocess.check_output([cli, '--version'], text=True).strip()}
    cam = pp_eda.gerbers(design)['verification']
    blockers = []
    if not cam['ok']:
        blockers.append('CAM read-back did not match the board')
    if any(row['severity'] == 'error' for row in erc):
        blockers.append('Circuit ERC errors found')
    if generated['issues']:
        blockers.append('Circuit-to-footprint conversion reported issues')
    blockers.extend('Circuit source gap: ' + gap for gap in info.get('gaps', []))
    if not comparison['placed_circuit_matches']:
        blockers.append('Circuit-to-PCB differences found')
    if description['missing']:
        blockers.append('Missing circuit footprints: ' + ', '.join(p['ref'] for p in description['missing']))
    if geometry:
        blockers.append('Footprint geometry or library drift found')
    if drc['errors'] or drc['unrouted']:
        blockers.append('Native DRC or routing is incomplete')
    if not kicad:
        blockers.append('Independent KiCad DRC unavailable (set PP_KICAD_CLI)')
    elif kicad['errors'] or kicad['unconnected']:
        blockers.append('KiCad DRC or routing is incomplete')
    blockers.extend(q['reference'] + ': ' + q['reason'] for q in config.get('qualification', []) if q['status'] != 'qualified')
    if any(i.get('severity') in ('warning', 'error') for i in loaded['issues']):
        blockers.append('KiCad parser reported unsupported or unverified content')
    report = {'schema': 1, 'status': 'complete', 'name': config['name'], 'ready': not blockers, 'blockers': blockers,
              'comparison': comparison, 'footprint_differences': geometry,
              'native_drc': drc, 'circuit_erc': erc, 'cam_readback': cam, 'kicad_drc': kicad, 'parser_issues': loaded['issues'],
              'qualification': config.get('qualification', []),
              'inputs_sha256': inputs, 'engine_version': pp_eda.version(),
              'tracks': len(design['board']['tracks']), 'vias': len(design['board']['vias'])}
    (target / 'review.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf8')
    (target / 'review.txt').write_text(config['name'] + '\n' + f"{comparison['pins_checked']} pins checked; {len(comparison['differences'])} circuit differences; {len(geometry)} footprint differences.\n" + '\n'.join('BLOCKED: ' + b for b in blockers) + '\n', encoding='utf8')
    (target / 'expected-board.json').write_text(json.dumps(expected, indent=2) + '\n', encoding='utf8')
    print(f"{len(design['components'])} parts; {comparison['pins_checked']} pins checked; {len(comparison['differences'])} circuit differences; {len(geometry)} footprint differences")
    print(f"Native DRC: {drc['errors']} errors, {drc['unrouted']} unrouted; KiCad: {kicad}")
    for blocker in blockers:
        print('BLOCKED: ' + blocker)
    print('Report: ' + str((target / 'review.json').resolve()))
    return report


from contextlib import contextmanager
@contextmanager
def _library(recipe):
    import shutil
    folder = recipe.library()
    try:
        yield folder
    finally:
        shutil.rmtree(folder)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path)
    parser.add_argument('--experimental', action='store_true', help='review the saved encoder/LED-ring draft')
    parser.add_argument('--board', type=Path)
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    if args.experimental and args.config:
        parser.error('Choose --experimental or --config')
    config = args.config or ROOT / 'eda/examples/mc00_rotary_oled' / ('workflow-experimental.json' if args.experimental else 'workflow.json')
    out = args.out or (ROOT / 'build/encoder-layout-review' if args.experimental else None)
    report = run(config, args.board, out)
    return 0 if report['ready'] else 2


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (ValueError, OSError, RuntimeError, pp_eda.EdaError) as error:
        print('Review failed: ' + str(error), file=sys.stderr)
        sys.exit(1)
