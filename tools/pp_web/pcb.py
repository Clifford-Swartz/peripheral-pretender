"""Small, attributed KiCad footprint library and validated PCB placement edits."""
from pathlib import Path
import json
import math
import re
from copy import deepcopy
from . import pcb_routing

ROOT = Path(__file__).with_name('footprints')
REVISION = '3e7accd769f920dd03d911a1f65631490d4f2fdf'


def parse(text):
    tokens = re.findall(r'"(?:\\.|[^"\\])*"|[^\s()]+|[()]', text)
    stack = [[]]
    for token in tokens:
        if token == '(':
            node = []; stack[-1].append(node); stack.append(node)
        elif token == ')':
            stack.pop()
        else:
            stack[-1].append(json.loads(token) if token.startswith('"') else token)
    return stack[0][0]


def child(node, name):
    return next((v[1:] for v in node if isinstance(v, list) and v[0] == name), [])


def load_library():
    result = {}
    for path in sorted(ROOT.glob('*.kicad_mod')):
        tree = parse(path.read_text(encoding='utf8'))
        pads, paste, lines, polygons = [], [], [], []
        for node in tree:
            if not isinstance(node, list): continue
            if node[0] == 'pad':
                layers = child(node, 'layers')
                at = list(map(float, child(node, 'at')))
                size = list(map(float, child(node, 'size')))
                if len(at) > 2 and abs(at[2]) % 180 == 90: size.reverse()
                geometry = {'number':node[1], 'x':at[0], 'y':at[1],
                             'width':size[0], 'height':size[1], 'shape':node[3],
                             'radius':min(size)*float((child(node,'roundrect_rratio') or [0])[0]), 'layers':layers}
                if any(layer.endswith('.Cu') for layer in layers):
                    pads.append(geometry)
                elif 'F.Paste' in layers:
                    paste.append(geometry)
            if node[0] == 'fp_line' and child(node,'layer') == ['F.SilkS']:
                lines.append([*map(float,child(node,'start')), *map(float,child(node,'end'))])
            if node[0] == 'fp_poly' and child(node,'layer') == ['F.SilkS']:
                points=[list(map(float,p[1:])) for p in child(node,'pts') if isinstance(p,list) and p[0]=='xy']
                polygons.append({'points':points,'fill':'solid' if (child(node,'fill') or ['none'])[0] in ('yes','solid') else 'none'})
        reference = next(n for n in tree if isinstance(n,list) and n[:2] == ['property','Reference'])
        ref = list(map(float,child(reference,'at')))[:2]
        source = next((n[2] for n in tree if isinstance(n,list) and n[:2] == ['property','PP_Source']), None)
        result[path.stem] = {'id':path.stem, 'pads':pads, 'paste_apertures':paste, 'silk':lines, 'silk_polygons':polygons, 'reference':ref,
                            'source':source or f'https://gitlab.com/kicad/libraries/kicad-footprints/-/blob/{REVISION}/'+
                            ('Package_QFP' if path.stem.startswith('TQFP') else 'Resistor_SMD' if path.stem.startswith('R_') else 'Capacitor_SMD' if path.stem.startswith('C_') else 'LED_SMD')+'.pretty/'+path.name}
    return result


LIBRARY = load_library()


def options(component):
    if component['kind'] == 'mcu':
        p = component.get('package') or {}
        name = p.get('footprint') or {'TQFP48':'TQFP-48_7x7mm_P0.5mm','TQFP64':'TQFP-64_10x10mm_P0.5mm',
                'TQFP100':'TQFP-100_14x14mm_P0.5mm'}.get(p.get('name'))
        if p.get('footprint') and name in LIBRARY:
            if {pad['number'] for pad in LIBRARY[name]['pads']} != {pin['number'] for pin in component['pins']}:
                return []
        return [name] if name in LIBRARY else []
    return {'resistor':['R_0805_2012Metric'], 'capacitor':['C_0805_2012Metric'],
            'led':['LED_0805_2012Metric']}.get(component['model'].split(':')[0], [])


MAKE_BOARD = "Make a board from this"


MAKES = ("Makes a new design on this workspace: the chip with the circuit "
         "its data sheet asks for and each Click's functional circuit, every "
         "net carried over pad for pad, running the same firmware. The "
         "prototype is kept in a file beside the workspace.")


def states(data, product_devices=(), examples=None, lacks=None,
           click_records=()):
    """What PCB can say about each component: {id: {"state", "label",
    "detail", "action"}}. "placed" and "unassigned" have a footprint in
    the library; "no-footprint" is a part or package the library lacks;
    "prototype" is a dev board or a Click, which has no footprint at all:
    a PCB starts from the chip (docs/design/product-board.md). Its action
    is the step that design describes ("make-board": product.convert),
    enabled once the chip (@product_devices: those with a support-circuit
    record) and every Click on the board (@click_records: those with a
    functional-circuit record) have what it needs. @lacks: {board key:
    what its conversion still lacks}; the reason shown while disabled.
    @examples: {device: {"id", "name"}} of the template that shows a
    chip's record as a board."""
    pcb = data['views']['pcb']
    lacks = lacks or {}
    out = {}

    def make(key, **more):
        """The step for the board with @key, and whether it can be done"""
        missing = lacks.get(key)
        return {'id': 'make-board', 'label': MAKE_BOARD,
                'enabled': missing == [], 'twin': key, **more,
                'why': MAKES if missing == [] else
                '; '.join(m[:1].upper() + m[1:] for m in missing or
                          ['Not known for this board'])
                + ' (docs/design/product-board.md).'}

    for c in data['components']:
        cid, choices = c['id'], options(c)
        action = None
        if c['model'].startswith('click:'):
            chip = c['properties'].get('chip')
            state, label = 'prototype', 'Click board: no footprint'
            detail = (f"On a product board the {c['name']} becomes its "
                      f"functional circuit{' (' + chip + ')' if chip else ''}"
                      ": what it is for and what that needs to work. Its "
                      "headers, power LED and jumpers stay behind.")
            key = c['source'].split(':', 1)[1].split('/')[0] \
                if c['source'].startswith('slot:') else None
            action = make(key, record=c['properties'].get('click')
                          in click_records)
            if key is None:
                action.update(enabled=False, why=(
                    'A Click wired on the bench: put it on a socket of its '
                    'board first (docs/design/product-board.md).'))
        elif c['kind'] == 'assembly' and c['source'].startswith('twin:'):
            device = (c['properties'].get('device') or '').upper()
            ready = device.lower() in product_devices
            state, label = 'prototype', 'Dev board: no footprint'
            detail = (f"A PCB starts from the chip{' (' + device + ')' if device else ''}"
                      f", not from the {c['name']}: the MCU plus the support "
                      "circuit its data sheet requires.")
            action = make(c['source'][5:], device=device.lower(),
                          record=ready,
                          example=(examples or {}).get(device.lower()))
        elif pcb['assignments'].get(cid) and cid in pcb['placements']:
            state, label, detail = 'placed', 'Placed', pcb['assignments'][cid]
        elif choices:
            state, label = 'unassigned', 'Footprint not assigned'
            detail = 'Choose its land pattern: ' + ', '.join(choices)
        else:
            what = (c.get('package') or {}).get('name') if c['kind'] == 'mcu' \
                else c['name']
            state, label = 'no-footprint', 'No footprint in the library'
            detail = f"No footprint is bundled for {what or c['name']} yet."
        out[cid] = {'state': state, 'label': label, 'detail': detail,
                    'action': action}
    return out


def pin_map(component):
    if component['kind'] == 'mcu': return {p['number']:p['id'] for p in component['pins']}
    from .bench import PACKAGED
    kind = component['model'].split(':')[0]
    if kind in PACKAGED:
        numbers = {str(number) for number, _ in PACKAGED[kind]['pins']}
        return {p['number']: p['id'] for p in component['pins'] if p['number'] in numbers}
    mapping = {'a':'2','k':'1'} if kind in ('led', 'diode') else {'a':'1','b':'2'}
    return {mapping[p['number']]:p['id'] for p in component['pins'] if p['number'] in mapping}


def edit(project, request):
    data = project.data
    pcb = deepcopy(data['views']['pcb'])
    action = request.get('action')
    if action == 'simulate-routed':
        if 'session' in request or 'revision' in request:
            native = pcb.get('native') or {}
            if request.get('session') != native.get('session') or type(request.get('revision')) is not int or request['revision'] != native.get('revision', 0):
                raise ValueError('PCB session/revision changed; refresh before changing simulation mode.')
        if type(request.get('enabled')) is not bool:
            raise ValueError('Choose whether routed digital simulation is enabled.')
        pcb['simulate_routed'] = request['enabled']
    elif action == 'import-kicad':
        from . import pcb_native
        pcb['native'] = pcb_native.load(data, request)
    elif pcb.get('native') and action in ('native-edit', 'native-undo', 'native-redo'):
        from . import pcb_native
        pcb['native'] = pcb_native.edit(pcb['native'], request)
    elif pcb.get('native'):
        raise ValueError('This operation is unsupported on an imported Rust PCB. Native placement, track deletion and PCB undo/redo are available; legacy outline/assignment/routing edits cannot modify it.')
    elif action == 'route':
        pcb['routes'].append(pcb_routing.add(data,request,LIBRARY,pin_map))
    elif action == 'delete-route':
        rid=request.get('route')
        if not isinstance(rid,str) or not any(r['id']==rid for r in pcb['routes']):
            raise ValueError('choose an existing route')
        pcb['routes']=[r for r in pcb['routes'] if r['id']!=rid]
    elif action == 'outline':
        width,height = request.get('width'),request.get('height')
        if any(isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) or not 10 <= v <= 500 for v in (width,height)):
            raise ValueError('board dimensions must be between 10 and 500 mm')
        pcb['outline'] = [[0,0],[width,0],[width,height],[0,height]]
    else:
        component = next((c for c in data['components'] if c['id'] == request.get('component')),None)
        if not component: raise ValueError('choose a component in this project')
        cid = component['id']
        if action == 'assign':
            footprint = request.get('footprint')
            if footprint is not None and footprint not in options(component):
                raise ValueError('footprint does not match this component')
            if footprint is None:
                pcb['assignments'].pop(cid,None);pcb['placements'].pop(cid,None);pcb['rotations'].pop(cid,None)
            else:
                pcb['assignments'][cid] = footprint
                index = list(data['components']).index(component)
                pcb['placements'].setdefault(cid,[10+(index%3)*15,10+(index//3)*15])
                pcb['rotations'].setdefault(cid,0)
        elif action == 'place':
            if cid not in pcb['assignments']: raise ValueError('assign a footprint first')
            at = request.get('at')
            if not isinstance(at,list) or len(at)!=2 or any(isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) or abs(v)>1000 for v in at):
                raise ValueError('placement must use finite millimetre coordinates within 1000')
            angle = request.get('rotation',pcb['rotations'].get(cid,0))
            if isinstance(angle,bool) or angle not in (0,90,180,270): raise ValueError('rotation must be 0, 90, 180 or 270 degrees')
            pcb['placements'][cid]=at;pcb['rotations'][cid]=angle
        else: raise ValueError('unknown PCB edit')
    data['views']['pcb'] = pcb


def native_report(data):
    if data["views"]["pcb"].get("native"):
        from . import pcb_native
        return pcb_native.report(data)
    return None
