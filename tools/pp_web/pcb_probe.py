"""Read-only physical-pad to simulation-endpoint bindings; never match net names."""
from collections import defaultdict
from . import pcb_native


def bindings(document, pin_map, catalog=None):
    from .probe_catalog import load
    catalog = catalog if catalog is not None else load()[0]
    components = document['components']
    pins = {p['id']: p for c in components for p in c['pins']}
    logical = {p: n['id'] for n in document['nets'] for p in n['pins']}
    nets = {n['id']: n for n in document['nets']}

    def net_ends(pin):
        net = nets.get(logical.get(pin['id']))
        return sorted({e for pid in net['pins'] for e in pins.get(pid, {}).get('endpoints', [])} |
                      {'rail:' + r for r in net['rails']}) if net else pin['endpoints']

    def anchor(pin):
        ends = net_ends(pin)
        # A GPIO or rail is a stronger identity than its connector alias.
        stable = sorted(e for e in ends if e.startswith(('pin:', 'rail:')))
        return logical.get(pin['id'], (stable or sorted(ends) or [pin['id']])[0]), ends

    native = document['views']['pcb'].get('native')
    if not native:
        records = {c['id']: {number: {'reference': c['ref'], 'number': number,
                    'name': pins[pid]['name'], 'net': next((n['name'] for n in document['nets'] if pid in n['pins']), ''),
                    'status': 'mapped' if pins[pid]['endpoints'] else 'unmapped',
                    'endpoints': net_ends(pins[pid])}
                for number, pid in pin_map(c).items()} for c in components}
        annotate_terminals(document, records)
        return records

    design = native['design']
    stale = pcb_native.signature(document) != native['graph_signature']
    net_of = {(node['reference'], node['pin']): net['name'] for net in design['nets'] for node in net['nodes']}
    anchors, records = defaultdict(list), {}
    for physical in design['components']:
        ref = physical['reference']
        matches = [c for c in components if c['ref'] == ref and c['kind'] != 'assembly']
        # Product U1 can represent the same MCU inside a development board.
        # Require a unique exact device match on both sides, not a reference guess.
        if physical['kind'] == 'mcu':
            matches = [c for c in components if c['source'].startswith('twin:') and
                       pcb_native.device_matches(physical, c['properties'].get('device', ''), catalog)]
            device = matches[0]['properties']['device'] if len(matches) == 1 else ''
            if sum(c['kind'] == 'mcu' and pcb_native.device_matches(c, device, catalog) for c in design['components']) != 1:
                matches = []
        chosen = matches[0] if len(matches) == 1 else None
        numbers = pin_map(chosen) if chosen else {}
        names = {p['number']: p.get('name', '') for p in physical['pins']}
        disconnected = {p['number'] for p in physical['pins'] if p.get('no_connect')}
        records[ref] = {}
        for pad in pcb_native.copper_pads(physical):
            number = pad['number']
            net = net_of.get((ref, number), '')
            record = {'reference': ref, 'number': number, 'name': names.get(number, ''),
                      'net': net, 'status': 'stale' if stale else 'mechanical' if not number else 'no_connect' if number in disconnected and not net else 'unmapped', 'endpoints': []}
            records[ref][number] = record
            if record['status'] in ('mechanical', 'no_connect'):
                continue
            candidates = [pins[numbers[number]]] if number in numbers else []
            if chosen and physical['kind'] == 'mcu' and chosen['kind'] == 'mcu':
                candidates = [p for p in candidates if p['name'] == names.get(number)]
            if chosen and physical['kind'] == 'mcu' and chosen['kind'] == 'assembly':
                endpoint = f"pin:{chosen['source'][5:]}/{names.get(number, '')}"
                candidates = [p for p in chosen['pins'] if endpoint in p['endpoints']]
            for pin in candidates:
                if pin['endpoints']:
                    key, ends = anchor(pin)
                    anchors[net or (ref, number)].append((key, ends))
    for ref, pads in records.items():
        for number, record in pads.items():
            group = anchors[record['net'] or (ref, number)]
            if stale or not group or record['status'] in ('mechanical', 'no_connect'):
                continue
            if len({key for key, _ in group}) != 1:
                record['status'] = 'conflict'
                continue
            record.update(status='mapped', endpoints=sorted({e for _, ends in group for e in ends}))
    annotate_models(document, records, catalog)
    annotate_terminals(document, records)
    return records


def annotate_terminals(document, records):
    """Package power/system pins are references, not hidden signal sources."""
    import re
    solver_ends = {e for c in document['components'] for p in c['pins']
                   if p.get('number') in c.get('solver_terminals', []) for e in p['endpoints']}
    for pads in records.values():
        for record in pads.values():
            ends = record.get('endpoints', [])
            owners = sorted({m[1] for e in ends if (m := re.match(r'^(?:hole|pin|slot|terminal):([^/]+)/', e))})
            if owners:
                record['owners'] = owners
            if (record['status'] == 'mapped' and any(e.startswith('terminal:') for e in ends)
                    and not record.get('telemetry') and not record.get('unavailable')
                    and not any(e.startswith(('pin:', 'rail:')) or e in solver_ends for e in ends)):
                record['unavailable'] = 'Package wiring reference; no digital or electrical signal model. Wire to a modeled net for solver values. Supply wiring does not power-gate the CPU.'


def annotate_models(document, records, catalog=None):
    """Compile reusable model capabilities against this project's part identities."""
    from .probe_catalog import load
    catalog = catalog if catalog is not None else load()[0]
    design = document.get('design') or {}
    twin = design.get('twin')
    by_net = defaultdict(list)
    for pads in records.values():
        for record in pads.values():
            if record['net']:
                by_net[record['net']].append(record)

    def apply(ref, number, **metadata):
        record = records.get(ref, {}).get(str(number))
        if not record:
            return
        for target in by_net.get(record['net'], [record]):
            if target['status'] != 'mapped':
                continue
            if 'telemetry' in metadata and target.get('telemetry') not in (None, metadata['telemetry']):
                target.pop('telemetry', None)
                target['unavailable'] = 'Multiple peripheral models claim this net; inspect model bindings.'
            else:
                target.update(metadata)

    for slot, circuit in design.get('circuits', {}).items():
        profile = catalog['circuits'].get(circuit.get('model'), {})
        parts = circuit.get('parts', {})
        for rule in profile.get('signals', []):
            for number, bit in zip(rule['pins'], rule['bits']):
                apply(parts.get(rule['part']), number, telemetry={
                    'kind': rule['kind'], 'twin': twin, 'property': slot + '.' + rule['property'], 'bit': bit})
        for rule in profile.get('unavailable', []):
            for number in rule['pins']:
                apply(parts.get(rule['part']), number, unavailable=rule['reason'])
        for rule in profile.get('internal_unavailable', []):
            for original in rule['parts']:
                ref = parts.get(original)
                for number, record in records.get(ref, {}).items():
                    if record['status'] == 'mapped' and not any(e.startswith(('rail:', 'pin:')) for e in record['endpoints']):
                        apply(ref, number, unavailable=rule['reason'])
    native = document['views']['pcb'].get('native', {}).get('design', {})
    for rule in catalog.get('components', []):
        for component in document['components']:
            if component['kind'] != rule['kind']:
                continue
            device = component.get('properties', {}).get('device', '').lower()
            if component['kind'] == 'mcu':
                matches = [c for c in native.get('components', []) if device and
                           c['kind'] == 'mcu' and pcb_native.device_matches(c, device, catalog)]
            else:
                matches = [c for c in native.get('components', []) if c['reference'] == component['ref']]
            if len(matches) == 1:
                for number, record in records.get(matches[0]['reference'], {}).items():
                    if record['name'] in rule['pin_names']:
                        apply(matches[0]['reference'], number, unavailable=rule['reason'])
    for component in unqualified_components(document, catalog):
        for number, record in records.get(component['ref'], {}).items():
            if record['status'] == 'mapped' and not any(e.startswith(('rail:', 'pin:')) for e in record['endpoints']):
                apply(component['ref'], number, unavailable='No reusable electrical probe model is registered for this component.')


def unqualified_components(document, catalog):
    from .bench import PACKAGED
    claimed = {ref for circuit in (document.get('design') or {}).get('circuits', {}).values()
               if circuit.get('model') in catalog['circuits'] for ref in circuit.get('parts', {}).values()}
    return [c for c in document['components']
            if PACKAGED.get(c['model'].split(':')[0], {}).get('class') not in (None, 'connector') and c['ref'] not in claimed]


def report(document, records, snapshot=None):
    """Derived diagnostics regenerated with imports, edits and circuit changes."""
    from collections import Counter
    from .probe_catalog import load
    catalog, revision = snapshot if snapshot is not None else load()
    native = document['views']['pcb'].get('native')
    counts = Counter()
    for component in (native or {}).get('design', {}).get('components', []):
        for pad in pcb_native.copper_pads(component):
            counts[records.get(component['reference'], {}).get(pad['number'], {}).get('status', 'unmapped')] += 1
    entries = [p for pads in records.values() for p in pads.values()]
    gaps = [{k: p[k] for k in ('reference', 'number', 'status')} for p in entries if p['status'] not in ('mapped', 'no_connect', 'mechanical')]
    models = {c['model'] for c in (document.get('design') or {}).get('circuits', {}).values() if c.get('model')}
    missing = sorted(models - catalog['circuits'].keys())
    unavailable = [{k: p[k] for k in ('reference', 'number', 'unavailable')} for p in entries if p.get('unavailable')]
    unqualified = [{'reference': c['ref'], 'model': c['model']} for c in unqualified_components(document, catalog)]
    return {'schema': 1, 'catalog_sha256': revision, 'counts': dict(counts),
            'unique_mapped_terminals': sum(p['status'] == 'mapped' for p in entries),
            'binding_complete': bool(native) and not gaps, 'gaps': gaps,
            'models': sorted(models), 'missing_model_profiles': missing,
            'unqualified_components': unqualified,
            'unavailable_electrical_models': unavailable,
            'electrical_model_complete': bool(native) and not gaps and not missing and not unavailable and not unqualified}


def compile_project(document, pin_map):
    """One definition snapshot for both the generated bindings and their report."""
    from .probe_catalog import load
    snapshot = load()
    result = bindings(document, pin_map, snapshot[0])
    return result, report(document, result, snapshot)


def sample(binding, targets, solved, owner=None):
    """Bounded read-only simulator snapshot for MCP/API clients; no display frames."""
    import re
    import math
    def word(value):
        return type(value) in (int, float) and -0x80000000 <= value <= 0xffffffff and int(value) == value
    if binding['status'] != 'mapped':
        return {'available': False, 'reason': binding['status']}
    if binding.get('unavailable'):
        return {'available': False, 'reason': binding['unavailable']}
    if owner and not targets.get(owner, {}).get('running'):
        return {'available': False, 'reason': 'Simulator stopped; run firmware for fresh telemetry.'}
    if binding.get('owners') and not any(targets.get(key, {}).get('running') for key in binding['owners']):
        return {'available': False, 'reason': 'Simulator stopped; run firmware for fresh telemetry.'}
    source = binding.get('telemetry')
    if source:
        target = targets.get(source['twin'], {})
        if not target.get('running'):
            return {'available': False, 'reason': 'Simulator stopped.'}
        value = target.get('clicks', {}).get(source['property'])
        if not word(value) or type(source['bit']) is not int or not 0 <= source['bit'] < 32:
            return {'available': False, 'reason': 'Waiting for peripheral model telemetry.'}
        return {'available': True, 'source': 'peripheral_model', 'kind': source['kind'],
                'level': (int(value) >> source['bit']) & 1, 'property': source['property'],
                'bit': source['bit'], 'voltage_modelled': False}
    digital = []
    for endpoint in binding['endpoints']:
        match = re.fullmatch(r'pin:([^/]+)/P([A-Z])(\d+)', endpoint)
        if not match:
            continue
        key, group, bit = match[1], match[2].lower(), int(match[3])
        target = targets.get(key, {})
        mask = target.get('levels', {}).get(group)
        if 0 <= bit < 32 and target.get('running') and word(mask):
            digital.append({'endpoint': endpoint, 'level': (int(mask) >> bit) & 1})
    volts = next((solved.get('nets', {})[e] for e in binding['endpoints'] if e in solved.get('nets', {})), None)
    if type(volts) not in (int, float) or not math.isfinite(volts):
        volts = None
    if len({p['level'] for p in digital})>1:
        return {'available': False, 'reason': 'Conflicting GPIO samples on this net; inspect simulator wiring.'}
    return {'available': bool(digital) or volts is not None, 'source': 'simulator_snapshot',
            'digital': digital[:12], 'volts': volts, 'solver': solved.get('solver'),
            'reason': None if digital or volts is not None else 'Waiting for simulator telemetry.'}
