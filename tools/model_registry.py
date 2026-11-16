"""Versioned, evidence-scoped model coverage. Never infer support from a family name."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from tools import store

ROOT = Path(__file__).resolve().parents[1]
REGISTRY = ROOT / 'models' / 'registry.json'
STATUSES = {'partial', 'approximate', 'unsupported'}


def content_path(relative):
    # Tests and callers may bind evidence to a separate source tree.
    return store.path(relative) if ROOT == store.ROOT else ROOT / relative


def load_registry(path=None):
    path = path or content_path('models/registry.json')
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
    registered = {m['device'] for m in data['models']}
    available = {p.stem for root in store.roots()
                 for p in (root / 'devices').glob('*.json')}
    for exact in sorted(available - registered):
        data['models'].append({
            'device': exact, 'model_version': 'unreviewed-feature-coverage',
            'package_scope': 'Only explicit board/package maps; no inferred package support.',
            'features': [{'id': 'firmware', 'status': 'partial',
                'scope': 'Exact device register data is present; consult its board acceptance suite.',
                'limitations': ['No reviewed per-feature coverage entry yet. Generated registers do not establish behavior or silicon validation.'],
                'evidence': [{'kind': 'configuration', 'path': f'devices/{exact}.json',
                              'scope': 'Exact device register and signal data, not a functional test.'}]}]})
    if board:
        folder = store.board(board) if Path(board).name == board else None
        if folder is None:
            raise ValueError('Unknown board')
        bp = folder / 'board.json'
        definition = json.loads(bp.read_text(encoding='utf-8'))
        actual = definition.get('device', '').lower()
        if device and device.lower() != actual:
            raise ValueError('Board and device do not match')
        device = actual
        manifest = definition.get('manifest')
        support = {}
        if manifest:
            support = json.loads(content_path(manifest).read_text(encoding='utf-8')).get('support', {})
        fidelity = definition.get('fidelity', {})
        scoped = fidelity.get('comparisons', {})
        compared = support.get('hardware_compared', fidelity.get('level') == 'silicon' or scoped.get('hardware_compared') is True)
        data['board'] = {'id': board, 'device': actual,
                         'hardware_compared': compared, 'fidelity': fidelity,
                         'limitations': support.get('not_validated', scoped.get('limitations', [] if compared else
                             ['Not validated against physical hardware on this kit.', fidelity.get('checked', 'No board-specific evidence recorded.')])),
                         'note': 'Consult board-specific captures; chip or sibling-board evidence is not board validation.'}
        if scoped:
            data['board']['comparison_scope'] = scoped.get('scope', [])
            data['board']['additional_evidence'] = scoped.get('additional_evidence', [])
    if device:
        data['models'] = [m for m in data['models'] if m['device'] == device.lower()]
        if not data['models']:
            raise ValueError('Unknown device; no coverage is claimed')
    data['examples'] = [e for e in data.get('examples', []) if not device or e['device'] == device.lower()]
    for example in data['examples']:
        evidence_path = content_path('models/evidence/' + example['id'] + '.json')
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
                    p = content_path(p)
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
                p = content_path(evidence['path'])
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
