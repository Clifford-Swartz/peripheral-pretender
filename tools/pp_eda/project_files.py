"""Small deterministic helpers for project-local KiCad libraries and BOM metadata."""
import os
from pathlib import Path
import json
from copy import deepcopy


def library_table(directory, design, roots):
    rows = ['(fp_lib_table', '  (version 7)']
    names = sorted({c['footprint']['name'].split(':')[0] for c in design['components'] if c.get('footprint') and ':' in c['footprint']['name']})
    for name in names:
        location = next((Path(root) / (name + '.pretty') for root in roots if (Path(root) / (name + '.pretty')).is_dir()), None)
        if location is None:
            raise ValueError('Missing footprint library: ' + name)
        try:
            uri = '${KIPRJMOD}/' + Path(os.path.relpath(location.resolve(), directory.resolve())).as_posix()
        except ValueError:
            uri = location.resolve().as_posix()
        rows.append('  (lib (name '+json.dumps(name)+') (type "KiCad") (uri '+json.dumps(uri)+') (options "") (descr "Peripheral Pretender project library"))')
    rows.append(')')
    (directory / 'fp-lib-table').write_text('\n'.join(rows) + '\n', encoding='utf8')


def metadata(design, expected, labels=None):
    from .review import compare
    issues = compare(expected, design)['differences']
    if any(d['kind'] not in ('value', 'mpn', 'manufacturer') for d in issues):
        raise ValueError('Metadata sync refused: geometry or connectivity differs: ' + json.dumps(issues))
    result = deepcopy(design)
    wanted = {p['ref']: p for p in expected['parts']}
    for c in result['components']:
        part = wanted[c['reference']]
        c['value'] = part['value']
        for field in ('mpn', 'manufacturer'):
            if field in part:
                c[field] = part[field]
        c['source'] = part.get('source', c.get('source', ''))
        props = c['footprint'].setdefault('properties', [])
        for key, value in {'Value': c['value'], 'MPN': part.get('mpn'), 'Manufacturer': part.get('manufacturer'), 'PP_Source': c['source']}.items():
            if value is None:
                continue
            prop = next((p for p in props if p['key'] == key), None)
            if prop is None:
                prop = {'key': key, 'at': [0, 0], 'layer': 'F.Fab', 'hide': True}
                props.append(prop)
            prop['value'] = value
        label = (labels or {}).get(c['reference'])
        if label:
            prop = next(p for p in props if p['key'] == 'Reference')
            prop['at'] = [round(v * 1e6) for v in label['at_mm']]
            if 'rotation_deg' in label:
                prop['rotation'] = round(label['rotation_deg'] * 1000)
            if 'font_mm' in label:
                prop.setdefault('style', {}).update(size=[round(label['font_mm'] * 1e6)] * 2, thickness=120000)
    return result
