"""Versioned, evidence-scoped model coverage. Never infer support from a family name."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REGISTRY = ROOT / 'models' / 'registry.json'
STATUSES = {'partial', 'approximate', 'unsupported'}


def load_registry(path=REGISTRY):
    data = json.loads(Path(path).read_text(encoding='utf-8'))
    if data.get('schema_version') != 1:
        raise ValueError('Unsupported model registry schema')
    ids = set()
    for model in data['models']:
        if model['device'] in ids:
            raise ValueError('Duplicate device in model registry')
        ids.add(model['device'])
        for feature in model['features']:
            if feature['status'] not in STATUSES:
                raise ValueError('Invalid feature status')
            if not feature['limitations']:
                raise ValueError('Coverage must state its limitations')
            for evidence in feature['evidence']:
                relative = Path(evidence['path'])
                if relative.is_absolute() or '..' in relative.parts:
                    raise ValueError('Evidence must be repository relative')
    return data


def coverage(device=None, board=None):
    """Return catalog claims and current source fingerprints, not a test-pass badge.

    Board validation never inherits a sibling board's silicon evidence.
    Unknown devices fail closed; all unlisted features remain unsupported.
    """
    data = deepcopy(load_registry())
    if board:
        bp = ROOT / 'tools' / 'pp_web' / 'boards' / board / 'board.json'
        if Path(board).name != board or not bp.is_file():
            raise ValueError('Unknown board')
        definition = json.loads(bp.read_text(encoding='utf-8'))
        actual = definition.get('device', '').lower()
        if device and device.lower() != actual:
            raise ValueError('Board and device do not match')
        device = actual
        manifest = definition.get('manifest')
        support = {}
        if manifest:
            support = json.loads((ROOT / manifest).read_text(encoding='utf-8')).get('support', {})
        data['board'] = {'id': board, 'device': actual,
                         'hardware_compared': support.get('hardware_compared'),
                         'limitations': support.get('not_validated', []),
                         'note': 'Consult board-specific captures; chip or sibling-board evidence is not board validation.'}
    if device:
        data['models'] = [m for m in data['models'] if m['device'] == device.lower()]
        if not data['models']:
            raise ValueError('Unknown device; no coverage is claimed')
    data['examples'] = [e for e in data.get('examples', []) if not device or e['device'] == device.lower()]
    for example in data['examples']:
        evidence_path = ROOT / 'models' / 'evidence' / (example['id'] + '.json')
        example['recorded_run'] = {'simulation': 'not recorded', 'physical_validation': 'pending'}
        if evidence_path.is_file():
            try:
                record = json.loads(evidence_path.read_text(encoding='utf-8'))
                inputs = record.get('inputs', {})
                matched = bool(inputs)
                for name, digest in inputs.items():
                    p = Path(name)
                    if p.is_absolute() or '..' in p.parts:
                        matched = False
                        break
                    p = ROOT / p
                    if not p.is_file() or hashlib.sha256(p.read_bytes()).hexdigest() != digest:
                        matched = False
                example['recorded_run'] = {
                    'simulation': record.get('simulation', 'unknown') if matched else 'stale or missing inputs',
                    'physical_validation': 'pending', 'inputs_match': matched,
                    'created_utc': record.get('created_utc'),
                    'qemu_sha256': record.get('runtime', {}).get('qemu_sha256'),
                    'scope': 'Recorded nominal simulation only; this is not a fresh run or silicon qualification.'}
            except (ValueError, OSError, TypeError):
                example['recorded_run']['simulation'] = 'invalid evidence'
    for model in data['models']:
        for feature in model['features']:
            for evidence in feature['evidence']:
                p = ROOT / evidence['path']
                evidence['available'] = p.is_file()
                evidence['sha256'] = hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None
    data['unlisted_features'] = 'unsupported'
    data['validation_note'] = 'Catalog coverage is not a passing test result. Simulation, analytic checks and physical measurements are separate evidence.'
    return data


def main():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--device')
    parser.add_argument('--board')
    args = parser.parse_args()
    try:
        print(json.dumps(coverage(args.device, args.board), indent=2))
    except ValueError as error:
        parser.exit(2, str(error) + '\n')


if __name__ == '__main__':
    main()
