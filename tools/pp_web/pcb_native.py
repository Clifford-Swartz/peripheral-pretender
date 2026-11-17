"""Lossless KiCad review snapshots, separate from the legacy pad-to-pad editor."""
import hashlib
import io
import json
import zipfile
from functools import lru_cache
from copy import deepcopy
from uuid import uuid4
from .. import pp_eda


def device_matches(component, device, catalog):
    """Match exact canonical/declared ordercodes; explicit MPN overrides Value."""
    import re
    from .. import store
    identity = (component.get('mpn') or component.get('value', '')).strip().casefold()
    device = device.strip().casefold()
    if not device or not re.fullmatch(r'[a-z0-9_-]+', device):
        return False
    if identity == device:
        return True
    aliases = catalog.get('device_aliases', {}).get(device, {}).get('ordercodes', [])
    descriptor = store.find('devices/' + device + '.json')
    if descriptor:
        aliases = aliases + [v.get('ordercode', '') for v in json.loads(descriptor.read_text(encoding='utf8')).get('device', {}).get('variants', [])]
    return identity in {code.casefold() for code in aliases}


def copper_pads(component):
    """Electrical terminals only; keep stencil/mask objects in the raw design."""
    return [p for p in (component.get('footprint') or {}).get('pads', [])
            if any(layer.endswith('.Cu') for layer in p.get('layers', []))]


def signature(data):
    # Circuit changes invalidate the review; moving simulation furniture does not.
    graph = {'components': [{k: c.get(k) for k in ('id', 'ref', 'kind', 'pins')} for c in data['components']],
             'nets': data['nets']}
    return hashlib.sha256(json.dumps(graph, sort_keys=True).encode()).hexdigest()


def load(data, request):
    board = request.get('board')
    project = request.get('project')
    if not isinstance(board, str) or len(board) > 20_000_000:
        raise ValueError('Choose a KiCad PCB file smaller than 20 MB.')
    if project is not None and (not isinstance(project, str) or len(project) > 5_000_000):
        raise ValueError('Invalid KiCad project file.')
    result = pp_eda.load_board(board, project)
    design = result['design']
    if not design.get('board') or not design.get('components'):
        raise ValueError('The file contains no populated PCB.')
    unsupported = []
    for c in design['components']:
        fp, placement = c.get('footprint'), c.get('placement')
        if not fp or not placement:
            continue
        if placement.get('side') != 'front':
            unsupported.append('bottom footprints')
        if any(p['shape'] not in ('rect', 'roundrect', 'circle', 'oval') for p in fp['pads']):
            unsupported.append('custom pad shapes')
    if unsupported:
        raise ValueError('This review renderer does not yet support: ' + ', '.join(sorted(set(unsupported))))
    pp_eda.board_scene(design)  # Refuse unsupported milling before publishing the import.
    return {'session': uuid4().hex, 'revision': 0, 'undo': [], 'redo': [], 'original_sha256': hashlib.sha256(board.encode()).hexdigest(), 'board': board, 'project': project, 'design': design,
            'sha256': hashlib.sha256(board.encode()).hexdigest(),
            'graph_signature': signature(data), 'issues': result.get('issues', [])}


@lru_cache(maxsize=4)
def analysis(board, project):
    design = pp_eda.load_board(board, project)['design']
    return {'scene': pp_eda.board_scene(design),
            'connectivity': pp_eda.board_connectivity(design),
            'drc': pp_eda.check(design, pp_eda.profile('jlcpcb-2layer-1oz'))}


def _public_command(command, depth=0):
    if depth > 8 or not isinstance(command, dict):
        return False
    kind = command.get('type')
    if kind in ('place_footprint', 'delete_tracks'):
        return True
    return kind == 'batch' and isinstance(command.get('edits'), list) and len(command['edits']) <= 512 and all(_public_command(c, depth + 1) for c in command['edits'])


def edit(native, request):
    """Called under the workspace edit lock. Rust owns all geometry mutations."""
    revision = native.get('revision', 0)
    session = native.get('session') or native.get('original_sha256') or native['sha256']
    if request.get('session') != session:
        raise ValueError('A different PCB was imported; refresh the board and retry.')
    if type(request.get('revision')) is not int or request['revision'] != revision:
        raise ValueError('PCB changed or the revision is missing; refresh the board and retry.')
    undo, redo = list(native.get('undo', [])), list(native.get('redo', []))
    action = request['action']
    if action == 'native-edit':
        command = request.get('command')
        if not _public_command(command):
            raise ValueError('Choose a supported physical PCB edit.')
    elif action == 'native-undo':
        if not undo:
            raise ValueError('No PCB edit to undo.')
        command = undo[-1]
    elif action == 'native-redo':
        if not redo:
            raise ValueError('No PCB edit to redo.')
        command = redo[-1]
    else:
        raise ValueError('Unknown native PCB action.')
    applied = pp_eda.edit_board(native['design'], command)
    if not applied['changed']:
        return native
    if action == 'native-edit':
        undo.append(applied['inverse']); redo.clear()
    elif action == 'native-undo':
        undo.pop(); redo.append(applied['inverse'])
    else:
        redo.pop(); undo.append(applied['inverse'])
    updated = deepcopy(native)
    updated.update(session=session, original_sha256=native.get('original_sha256', native['sha256']), design=applied['design'], board=pp_eda.save_board(applied['design']),
                   revision=revision + 1, undo=undo[-64:], redo=redo[-64:])
    updated['sha256'] = hashlib.sha256(updated['board'].encode()).hexdigest()
    return updated


def report(data):
    native = data['views']['pcb']['native']
    refs = {c['reference'] for c in native['design']['components']}
    missing = [c['ref'] for c in data['components'] if c['ref'] not in refs and c['kind'] != 'mcu']
    blockers = ['KiCad snapshot is for review. Manufacturing export requires a qualified circuit-to-board net and footprint comparison.']
    if missing:
        blockers.append('Circuit components absent from KiCad: ' + ', '.join(missing))
    if signature(data) != native['graph_signature']:
        blockers.append('Circuit changed since import; recheck and reimport the KiCad board.')
    checked = analysis(native['board'], native.get('project'))
    return {'scene': checked['scene'], 'connectivity': checked['connectivity'], 'drc': checked['drc'], 'revision': native.get('revision', 0),
            'undo_available': bool(native.get('undo')), 'redo_available': bool(native.get('redo')),
            'ready': False, 'outline_valid': bool(native['design']['board']['outline']),
            'blockers': blockers, 'warnings': native.get('issues', []), 'unassigned': missing,
            'unrouted': checked['drc']['unrouted'], 'unmapped_pins': None, 'copper_issues': checked['drc']['violations'], 'rules': {'profile': 'jlcpcb-2layer-1oz'}}


def export(data, mode):
    if mode not in ('review', 'fabrication'):
        raise ValueError('Unknown export mode')
    report_data = report(data)
    if mode == 'fabrication':
        raise ValueError('Export blocked: ' + ' '.join(report_data['blockers']))
    native = data['views']['pcb']['native']
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('board.kicad_pcb', native['board'])
        if native.get('project'):
            archive.writestr('board.kicad_pro', native['project'])
        archive.writestr('review-report.json', json.dumps({**{k: v for k, v in report_data.items() if k != 'scene'}, 'source_sha256': native['sha256']}, indent=2))
        archive.writestr('README.txt', 'KiCad source review snapshot. No manufacturing files.\n' + '\n'.join(report_data['blockers']))
    return output.getvalue(), 'REVIEW-KiCad-source.zip', report_data
