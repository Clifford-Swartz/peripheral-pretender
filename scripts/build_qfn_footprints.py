# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""QFN land patterns from reviewed catalog dimensions, not package artwork."""
import json
import math
import re


def footprint(chip, package):
    spec = package['land_pattern']
    name = package['footprint']
    if not re.fullmatch(r'[A-Za-z0-9_.+-]+', name) or spec['kind'] != 'qfn_quad':
        raise ValueError('Unsupported land-pattern name or kind')
    count, pitch, body = len(chip['pins']), package['pitch_mm'], package['body_mm']
    span_x, span_y = spec['contact_span_mm']
    length, width = spec['contact_size_mm']
    ep_x, ep_y = spec['exposed_land_mm']
    cols, rows = spec['paste']['columns'], spec['paste']['rows']
    wx, wy = spec['paste']['window_mm']
    px, py = spec['paste']['pitch_mm']
    values = [pitch, body, span_x, span_y, length, width, ep_x, ep_y, wx, wy, px, py]
    if (count < 4 or count % 4 or any(type(v) not in (int, float) or not math.isfinite(v) or v <= 0 for v in values)
            or any(type(v) is not int or not 1 <= v <= 32 for v in (rows, cols))
            or width >= pitch or wx >= px or wy >= py
            or (cols-1)*px+wx > ep_x or (rows-1)*py+wy > ep_y
            or span_x-length <= ep_x or span_y-length <= ep_y):
        raise ValueError('Invalid or overlapping QFN lands/stencil windows')
    ep = package.get('exposed_terminal', {}).get('number', 'EP')
    if not package.get('exposed_pad') or ep in map(str, range(1, count+1)):
        raise ValueError('QFN needs a separate exposed terminal')
    q = json.dumps
    f = lambda v: f'{v:.6f}'.rstrip('0').rstrip('.') if v else '0'
    source = spec['source']
    lines = [
        f'(footprint {q(name)} (version 20241229) (generator "peripheral-pretender")',
        '  (layer "F.Cu") (attr smd)',
        f'  (descr {q(spec["drawing"]+"; "+spec["choices"])})',
    ]
    for key, value, y, layer, hidden in [
        ('Reference', 'REF**', -4.8, 'F.SilkS', False), ('Value', name, 4.8, 'F.Fab', True),
        ('PP_Source', source['url'], 0, 'F.Fab', True),
        ('PP_Source_SHA256', source['sha256'], 0, 'F.Fab', True),
    ]:
        lines.append(f'  (property {q(key)} {q(value)} (at 0 {f(y)}) (layer {q(layer)})'
                     + (' (hide yes)' if hidden else '') + ' (effects (font (size 1 1) (thickness 0.15))))')
    extent = max(span_x, span_y)/2+length/2
    silk = extent+.225
    for a, b in [((-silk,-silk),(silk,-silk)), ((silk,-silk),(silk,silk)),
                 ((silk,silk),(-silk,silk)), ((-silk,silk),(-silk,-silk))]:
        lines.append(f'  (fp_line (start {f(a[0])} {f(a[1])}) (end {f(b[0])} {f(b[1])}) (stroke (width 0.12) (type solid)) (layer "F.SilkS"))')
    lines.append(f'  (fp_rect (start {f(-body/2)} {f(-body/2)}) (end {f(body/2)} {f(body/2)}) (stroke (width 0.1) (type solid)) (fill none) (layer "F.Fab"))')
    courtyard = extent+.375
    lines.append(f'  (fp_rect (start {f(-courtyard)} {f(-courtyard)}) (end {f(courtyard)} {f(courtyard)}) (stroke (width 0.05) (type solid)) (fill none) (layer "F.CrtYd"))')
    lines.append(f'  (fp_poly (pts (xy {f(-silk-.4)} {f(-silk)}) (xy {f(-silk-.4)} {f(-silk-.4)}) (xy {f(-silk)} {f(-silk-.4)})) (stroke (width 0.1) (type solid)) (fill solid) (layer "F.SilkS"))')
    start = (count//4-1)*pitch/2
    for i in range(count):
        side, row = divmod(i, count//4)
        a = start-row*pitch
        x, y = [(-span_x/2,-a), (-a,span_y/2), (span_x/2,a), (a,-span_y/2)][side]
        w, h = (length, width) if side % 2 == 0 else (width, length)
        lines.append(f'  (pad "{i+1}" smd roundrect (at {f(x)} {f(y)}) (size {f(w)} {f(h)}) (layers "F.Cu" "F.Mask" "F.Paste") (roundrect_rratio 0.5))')
    lines.append(f'  (pad {q(ep)} smd rect (at 0 0) (size {f(ep_x)} {f(ep_y)}) (layers "F.Cu" "F.Mask"))')
    for row in range(rows):
        for col in range(cols):
            x, y = (col-(cols-1)/2)*px, (row-(rows-1)/2)*py
            lines.append(f'  (pad "" smd rect (at {f(x)} {f(y)}) (size {f(wx)} {f(wy)}) (layers "F.Paste"))')
    return name, '\n'.join(lines+[')', ''])


def outputs(chips):
    for chip in chips:
        for package in chip['packages']:
            if package.get('land_pattern'):
                yield footprint(chip, package)
