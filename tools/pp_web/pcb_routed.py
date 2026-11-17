"""Copper-based digital peripheral attachment checks; intended wiring stays intact."""
from collections import defaultdict
from . import probe_catalog, pcb_native


def inspect(document, bindings, native_report, pin_map):
    enabled = bool(document['views']['pcb'].get('simulate_routed'))
    native = document['views']['pcb'].get('native')
    circuits = (document.get('design') or {}).get('circuits', {})
    result = {'enabled': enabled, 'blockers': [], 'circuits': {}, 'split_nets': [],
              'scope': 'Digital circuit-model connections only; analog circuitry follows the intended circuit. Changed attachments restart firmware.'}
    if not native or not circuits:
        result['blockers'].append('Import a PCB into a complete product circuit first.')
        return result
    if any(p['status'] not in ('mapped', 'mechanical', 'no_connect') for pads in bindings.values() for p in pads.values()):
        result['blockers'].append('Resolve missing, conflicting or stale pad bindings first.')
    if any(v['severity'] == 'error' and v['rule'] in ('clearance', 'hole-clearance', 'edge-clearance') for v in native_report['drc']['violations']):
        result['blockers'].append('Copper clearance/short or board-edge errors are not supported in routed simulation.')
    islands = defaultdict(set)
    groups = native_report['connectivity']['groups']
    for net, parts in groups.items():
        if len(parts) > 1:
            result['split_nets'].append({'net': net, 'islands': parts})
        for index, pads in enumerate(parts):
            for pad in pads:
                islands[(pad['reference'], pad['number'])].add((net, index))
    target = (document.get('design') or {}).get('twin')
    owner = next((c for c in document['components'] if c['source'] == 'twin:' + str(target)), None)
    device = owner.get('properties', {}).get('device', '').lower() if owner else ''
    catalog, _ = probe_catalog.load()
    chips = [c for c in native['design']['components'] if c['kind'] == 'mcu' and pcb_native.device_matches(c, device, catalog)]
    host_pads = defaultdict(set)
    if len(chips) == 1:
        for pin in chips[0]['pins']:
            host_pads[pin.get('name', '')] |= islands[(chips[0]['reference'], pin['number'])]
    for slot, circuit in circuits.items():
        required = catalog['circuits'].get(circuit.get('model'), {}).get('routed_required_roles')
        if not required:
            result['blockers'].append(f'{slot}: this circuit model has no routed-connection definition.')
            required = []
        roles = []
        for role in required:
            end = circuit.get('terminals', {}).get(role)
            candidates = [(c, p) for c in document['components'] for p in c['pins'] if end in p['endpoints']]
            connected, pads = False, []
            for c, pin in candidates:
                for number, pid in pin_map(c).items():
                    if pid != pin['id']:
                        continue
                    pads.append({'reference': c['ref'], 'number': number})
                    binding = bindings.get(c['ref'], {}).get(number, {})
                    expected = sorted({e.split('/', 1)[1] for e in binding.get('endpoints', []) if e.startswith('pin:' + str(target) + '/')})
                    # update_wired selects the first sorted GPIO on a role's
                    # intended net; test that exact host, not another tied pad.
                    connected |= bool(expected) and bool(islands[(c['ref'], number)] & host_pads[expected[0]])
            roles.append({'role': role, 'connected': connected, 'pads': pads})
        result['circuits'][slot] = {'name': circuit.get('name', slot), 'connected': bool(required) and all(r['connected'] for r in roles), 'roles': roles}
    if result['blockers']:
        for circuit in result['circuits'].values():
            circuit['connected'] = False
    return result


def constrain_probes(bindings, routed, connectivity):
    """Don't report a remote MCU's logic level on a cut-off peripheral pad."""
    if not routed['enabled']:
        return
    if routed['blockers']:
        for pads in bindings.values():
            for binding in pads.values():
                if binding['status'] == 'mapped':
                    binding['unavailable'] = 'Routed PCB simulation blocked: ' + ' '.join(routed['blockers'])
        return
    isolated = { (p['reference'], p['number']) for c in routed['circuits'].values()
                 for role in c['roles'] if not role['connected'] for p in role['pads'] }
    for parts in connectivity['groups'].values():
        for group in parts:
            if not any((p['reference'], p['number']) in isolated for p in group):
                continue
            for pad in group:
                binding = bindings.get(pad['reference'], {}).get(pad['number'])
                if binding and binding['status'] == 'mapped':
                    binding['unavailable'] = 'Routed PCB: this copper island is disconnected from its required MCU signal.'
    for pads in bindings.values():
        for binding in pads.values():
            telemetry = binding.get('telemetry')
            slot = telemetry['property'].split('.', 1)[0] if telemetry else None
            if slot in routed['circuits'] and not routed['circuits'][slot]['connected']:
                binding['unavailable'] = 'Routed PCB: peripheral model disconnected by a broken required signal path.'
