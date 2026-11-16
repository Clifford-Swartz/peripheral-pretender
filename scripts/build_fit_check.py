"""Create a two-page, calibrated mechanical fit-check PDF from the saved KiCad geometry."""
import argparse, hashlib, math, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import pp_eda
sys.path.insert(0, str(ROOT / 'build/pdf-deps'))
from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import letter
from reportlab.lib.units import mm


def draw_footprint(c, component, x, y, scale=1, labels=False):
    fp = component['footprint']
    c.saveState(); c.translate(x * mm, y * mm); c.scale(scale * mm, scale * mm)
    c.setLineWidth(.08 / scale)
    for p in fp['pads']:
        c.saveState(); c.translate(p['at'][0] / 1e6, -p['at'][1] / 1e6); c.rotate((p.get('rotation') or 0) / 1000)
        w, h = [v / 1e6 for v in p['size']]
        c.setFillGray(.88); c.setStrokeGray(.25)
        if p['shape'] == 'circle': c.circle(0, 0, w / 2, fill=1)
        else: c.rect(-w / 2, -h / 2, w, h, fill=1)
        drill = p.get('drill')
        if drill:
            w, h = drill['w'] / 1e6, drill.get('h', drill['w']) / 1e6
            c.setFillGray(1); c.roundRect(-w / 2, -h / 2, w, h, min(w, h) / 2, fill=1)
        c.restoreState()
        if labels and p['number']:
            c.setFillGray(0); c.setFont('Helvetica', 1.6 / scale)
            c.drawCentredString(p['at'][0] / 1e6, -p['at'][1] / 1e6 - 2.2, p['number'])
    for g in fp['graphics']:
        if g['layer'] != 'Edge.Cuts': continue
        c.setStrokeGray(0); c.setFillGray(1)
        if g['type'] == 'rect':
            a, b = g['start'], g['end']; x0, x1 = sorted([a[0] / 1e6, b[0] / 1e6]); y0, y1 = sorted([-a[1] / 1e6, -b[1] / 1e6])
            c.rect(x0, y0, x1 - x0, y1 - y0, fill=1)
    # Datum, deliberately not a claimed body outline.
    c.setStrokeGray(.5); c.line(-1, 0, 1, 0); c.line(0, -1, 0, 1)
    c.restoreState()


def text(c, x, y, message, size=9, bold=False):
    c.setFillGray(0); c.setFont('Helvetica-Bold' if bold else 'Helvetica', size); c.drawString(x * mm, y * mm, message)


def ruler(c, x, y, length=50, vertical=False):
    c.setStrokeGray(0); c.setLineWidth(.4)
    c.line(x * mm, y * mm, (x + (0 if vertical else length)) * mm, (y + (length if vertical else 0)) * mm)
    for i in range(0, length + 1, 10):
        px, py = x + (0 if vertical else i), y + (i if vertical else 0)
        c.line((px - (1.5 if vertical else 0)) * mm, (py - (0 if vertical else 1.5)) * mm, (px + (1.5 if vertical else 0)) * mm, (py + (0 if vertical else 1.5)) * mm)
    if vertical:
        c.saveState(); c.translate((x + 5) * mm, y * mm); c.rotate(90)
        c.setFont('Helvetica', 8); c.drawString(0, 0, f'{length} mm vertical calibration - measure before fitting'); c.restoreState()
    else:
        text(c, x, y - 6, f'{length} mm calibration - measure before using', 8)


def build(board_path, output):
    data = board_path.read_bytes(); design = pp_eda.load_board(data.decode('utf8'))['design']
    parts = {p['reference']: p for p in design['components']}
    output.parent.mkdir(parents=True, exist_ok=True)
    c = canvas.Canvas(str(output), pagesize=letter, pageCompression=1)
    c.setTitle('Peripheral Pretender - encoder and OLED mechanical fit check')
    text(c, 16, 260, 'Encoder + OLED mechanical fit check', 16, True)
    text(c, 16, 250, 'Print at Actual size / 100%. Disable Fit, Shrink and borderless scaling.', 10, True)
    text(c, 16, 243, 'DRAFT geometry. Orientation and real-part fit are NOT yet qualified.', 9)
    ruler(c, 20, 228)
    text(c, 22, 213, 'EC12D1564402 - 1:1', 10, True)
    text(c, 113, 213, 'PSP27801 tail - 1:1', 10, True)
    draw_footprint(c, parts['SW2'], 48, 193, 1, True)
    draw_footprint(c, parts['DS1'], 145, 193, 1, False)
    text(c, 125, 186, '1', 7); text(c, 155, 186, '34', 7)
    text(c, 16, 175, 'Encoder: five 1.05 mm drills; two nominal 2.05 x 2.15 mm rectangular openings.', 9)
    text(c, 16, 168, 'Encoder coordinates follow the maker mounting-face drawing; check handedness on the part.', 8)
    text(c, 16, 161, 'OLED: 34 lands at 0.7 mm pitch; two 0.7 mm alignment holes, 23.7 mm apart.', 9)
    text(c, 16, 154, 'Only the solder-tail pattern is defined here; the glass/module envelope is not asserted.', 8)
    text(c, 16, 140, 'Enlarged inspection guides - 3:1 (do not use these for scale fitting)', 10, True)
    draw_footprint(c, parts['SW2'], 48, 112, 3, True)
    draw_footprint(c, parts['DS1'], 145, 112, 3, False)
    text(c, 106, 99, 'Pin 1 at left in this draft; verify with actual module.', 8)
    for y, message in [(77, '[ ] Calibration verified in both axes'), (69, '[ ] Encoder A/B/C and switch D/E agree with the actual part'), (61, '[ ] Frame tabs fit, including the fabricator internal milling radius'), (53, '[ ] OLED pin 1, tail direction and alignment holes agree with module'), (45, '[ ] Module glass, knob and adjacent components have physical clearance')]: text(c, 16, y, message, 9)
    text(c, 16, 32, 'Part/revision: __________________   Checked by: _________________   Date: __________', 9)
    text(c, 16, 20, 'Sources: Alps EC12D update 2510 drawing 1; PSP27801 A01 (2013-10-16), page 20.', 8)
    c.showPage()
    text(c, 16, 260, 'Whole-board placement check - 1:1', 16, True)
    text(c, 16, 250, 'Top/component view. A printout cannot verify electrical performance or assembly tolerances.', 9)
    text(c, 16, 242, 'Check the 100 mm horizontal AND 50 mm vertical bars before laying parts on this sheet.', 8)
    ruler(c, 20, 227, 100)
    ruler(c, 175, 150, 50, True)
    bx, by, height = 35, 110, 72
    c.setLineWidth(.4); c.rect(bx * mm, by * mm, 92 * mm, height * mm)
    for component in design['components']:
        placement = component.get('placement')
        if not placement: continue
        x, y = placement['at']; angle = placement.get('rotation', 0) / 1000
        c.saveState(); c.translate((bx + x / 1e6) * mm, (by + height - y / 1e6) * mm); c.rotate(angle)
        draw_footprint(c, component, 0, 0)
        c.restoreState()
    text(c, 16, 95, 'This page uses saved KiCad pad positions, rotations, drill sizes and rectangular cutouts.', 9)
    text(c, 16, 87, 'Footprint outlines are pads/cutouts only; missing body envelopes are not clearance approval.', 9)
    text(c, 16, 75, 'Do not drill or order a board from this sheet. Record checks on page 1.', 10, True)
    text(c, 16, 55, 'Board: ' + board_path.name, 8)
    checksum = hashlib.sha256(data).hexdigest()
    text(c, 16, 47, 'Source SHA-256: ' + checksum[:32], 8)
    text(c, 16, 41, checksum[32:], 8)
    text(c, 16, 25, 'Generated by scripts/build_fit_check.py; all drawing lengths are vector millimetres.', 8)
    c.save()
    return output


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--out', type=Path, default=ROOT / 'output/pdf/encoder-oled-fit-check.pdf')
    args = p.parse_args()
    print(build(ROOT / 'eda/examples/mc00_rotary_oled/experimental-layout/MC00-rotary-OLED-EXPERIMENTAL.kicad_pcb', args.out))
