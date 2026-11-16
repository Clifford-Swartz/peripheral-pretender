"""Generate a PCB probe workspace from a reusable template or saved product circuit."""
import argparse
import asyncio
from pathlib import Path
import shutil
import sys
from collections import Counter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import json
from tools import store
from tools.pp_web import product
from tools.pp_web.server import App, TEMPLATES, ADAPTERS, template_firmware


def prepare(source, output, board, template='mc00-rotary-oled-board'):
    from tools.pp_web.probe_catalog import load
    load()  # Validate model definitions before touching an output workspace.
    if (source and source.resolve() == output.resolve()) or output.exists():
        raise ValueError('Choose a new output workspace; the source is retained unchanged.')
    output.parent.mkdir(parents=True, exist_ok=True)
    if source:
        original = App(None, None, workspace=source)
        if not (original.project.data.get('design') or {}).get('circuits'):
            raise ValueError('Source must be a full product-circuit workspace.')
        shutil.copy2(source, output)
        app = App(None, None, workspace=output)
    else:
        tpl = next((t for t in TEMPLATES if t['id'] == template), None)
        if not tpl or not tpl.get('product'):
            raise ValueError('Choose a product-circuit template.')
        want = tpl['product']
        app = App(tpl['board'], None, workspace=output)
        if want.get('from'):
            prototype = next(t for t in TEMPLATES if t['id'] == want['from'])
            proto_board = json.loads((store.board(prototype['board'])/'board.json').read_text(encoding='utf8'))
            made = product.convert(proto_board, prototype.get('clicks') or {}, ADAPTERS,
                                   key=app.primary.key, package=want.get('package'), bench=prototype.get('bench'))
        else:
            made = product.design(want['device'], want['package'], app.primary.key)
        app._take_design(app.primary, made, tpl.get('bench'))
        firmware = template_firmware(tpl)
        path = store.path(firmware) if firmware else None
        app.primary.kept_elf = path if path and path.is_file() else None
    if not (app.project.data.get('design') or {}).get('circuits'):
        raise ValueError('Source must be a full product-circuit workspace (Make a board from this).')
    project = board.with_suffix('.kicad_pro')
    error = asyncio.run(app.request({'type': 'pcb-edit', 'action': 'import-kicad',
        'board': board.read_text(encoding='utf8'),
        'project': project.read_text(encoding='utf8') if project.exists() else None}))
    if error:
        raise ValueError(error)
    app.project.data['ui']['view'] = 'pcb'
    app.save_workspace()
    doc = app.project_document()
    counts = Counter(doc['pcb_probe_bindings'][c['reference']][p['number']]['status']
                     for c in doc['views']['pcb']['native']['design']['components']
                     for p in (c.get('footprint') or {}).get('pads', []))
    print(dict(counts))
    print(f'Run: py -m tools.pp_web --workspace "{output}"')
    return counts


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--source', type=Path)
    mode.add_argument('--template', default='mc00-rotary-oled-board')
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--board', type=Path, default=Path('eda/examples/mc00_rotary_oled/experimental-layout/MC00-rotary-OLED-EXPERIMENTAL.kicad_pcb'))
    args = parser.parse_args()
    prepare(args.source, args.output, args.board, args.template)
