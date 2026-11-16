"""Compare a KiCad board with a generated circuit description, without moving copper."""
from collections import Counter


def compare(expected, design, missing=()):
    differences = []
    def issue(kind, **details):
        differences.append({'kind': kind, **details})
    def indexed(items, key, label):
        counts = Counter(c[key] for c in items)
        for ref, n in sorted(counts.items()):
            if n > 1:
                issue('duplicate-reference', reference=ref, source=label)
        return {c[key]: c for c in items}
    wanted = indexed(expected['parts'], 'ref', 'circuit')
    actual = indexed(design['components'], 'reference', 'pcb')
    for ref in sorted(wanted.keys() - actual.keys()):
        issue('missing-component', reference=ref)
    for ref in sorted(actual.keys() - wanted.keys()):
        issue('extra-component', reference=ref)
    # Preserve no-net pins in the comparison: adding copper to an unused pin is drift too.
    pin_nets = {}
    for net in design['nets']:
        for node in net['nodes']:
            key = (node['reference'], node['pin'])
            if key in pin_nets and pin_nets[key] != net['name']:
                issue('multiple-pad-nets', reference=key[0], pin=key[1])
            pin_nets[key] = net['name']
    checked = 0
    for ref in sorted(wanted.keys() & actual.keys()):
        a, b = wanted[ref], actual[ref]
        for field, found in [('value', b.get('value')), ('footprint', (b.get('footprint') or {}).get('name'))]:
            if a.get(field) != found:
                issue(field, reference=ref, expected=a.get(field), actual=found)
        properties = {p['key']: p['value'] for p in (b.get('footprint') or {}).get('properties', [])}
        for field, key in [('mpn', 'MPN'), ('manufacturer', 'Manufacturer')]:
            if a.get(field) and a[field] != properties.get(key):
                issue(field, reference=ref, expected=a[field], actual=properties.get(key))
        if not b.get('placement'):
            issue('unplaced-component', reference=ref)
        pads = {p['number'] for p in (b.get('footprint') or {}).get('pads', []) if p['number']}
        pins = {p['number']: p for p in a['pins']}
        for number in sorted(pins.keys() - pads):
            issue('missing-pad', reference=ref, pin=number)
        for number in sorted(pads - pins.keys()):
            issue('extra-pad', reference=ref, pin=number)
        for number, pin in sorted(pins.items()):
            checked += 1
            expect = pin.get('net') or None
            found = pin_nets.get((ref, number)) or None
            if expect != found:
                issue('pad-net', reference=ref, pin=number, expected=expect, actual=found)
    # Also flag unknown pads used by a net even if absent from the footprint itself.
    for (ref, number), net in sorted(pin_nets.items()):
        if ref not in actual or number not in {p['number'] for p in (actual[ref].get('footprint') or {}).get('pads', [])}:
            issue('net-without-pad', reference=ref, pin=number, actual=net)
    omitted = list(missing)
    return {'placed_circuit_matches': not differences, 'complete_circuit': not differences and not omitted,
            'expected_components': len(wanted), 'pcb_components': len(actual), 'pins_checked': checked,
            'differences': differences, 'missing_from_description': omitted}

def repair_hole_clearance(design, rules):
    """Repair only tracks that violate drill clearance; preserve the circuit and other copper.

    Temporary routing terminals expose the two cut ends to the router. They
    are removed before verification and never become physical board pads.
    A failed repair returns the original design.
    """
    from copy import deepcopy
    from uuid import uuid4
    from . import check, route
    before = check(design, rules)
    errors = [v for v in before['violations'] if v['severity'] == 'error']
    if not errors or any(v['rule'] != 'hole-clearance' for v in errors):
        return {'design': design, 'report': None}
    indices = sorted({item['index'] for v in errors for item in v['items'] if item['type'] == 'track'})
    if not indices:
        return {'design': design, 'report': None}
    working = deepcopy(design)
    removed = [working['board']['tracks'][i] for i in indices]
    working['board']['tracks'] = [t for i, t in enumerate(working['board']['tracks']) if i not in indices]
    refs = set()
    for track in removed:
        ref = '__REPAIR_' + uuid4().hex
        refs.add(ref)
        pads = [{'number': str(i + 1), 'at': p, 'shape': 'circle', 'size': [1000, 1000],
                 'kind': 'smd', 'layers': [track['layer']]} for i, p in enumerate([track['start'], track['end']])]
        working['components'].append({'id': ref, 'reference': ref, 'kind': 'connector',
            'pins': [{'number': '1'}, {'number': '2'}], 'footprint': {'name': ref, 'pads': pads},
            'placement': {'at': [0, 0], 'side': 'front'}})
        net = next(n for n in working['nets'] if n['name'] == track['net'])
        net['nodes'].extend([{'reference': ref, 'pin': '1'}, {'reference': ref, 'pin': '2'}])
    routed = route(working, rules)
    working = routed['design']
    working['components'] = [c for c in working['components'] if c['reference'] not in refs]
    for net in working['nets']:
        net['nodes'] = [p for p in net['nodes'] if p['reference'] not in refs]
    after = check(working, rules)
    ok = not after['errors'] and not after['unrouted']
    return {'design': working if ok else design, 'report': {'ok': ok, 'removed_tracks': indices,
            'outcome': routed['outcome'], 'after': after}}
