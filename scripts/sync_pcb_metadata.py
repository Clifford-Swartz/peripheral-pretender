"""Apply reviewed BOM/text updates without moving PCB copper or footprints."""
from pathlib import Path
import argparse, importlib.util, json, sys
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools import pp_eda
from tools.pp_eda.project_files import metadata, library_table


def sync(config_path):
    config = json.loads(config_path.read_text(encoding='utf8'))
    spec = importlib.util.spec_from_file_location('recipe', ROOT / config['generator'])
    recipe = importlib.util.module_from_spec(spec); spec.loader.exec_module(recipe)
    expected, _, _ = recipe.build()
    path = ROOT / config['board']
    board = path.read_text(encoding='utf8')
    project = path.with_suffix('.kicad_pro').read_text(encoding='utf8')
    design = pp_eda.load_board(board, project)['design']
    updated = metadata(design, expected, config.get('reference_labels'))
    assert updated['board'] == design['board'], 'Copper changed during metadata sync'
    assert [c['placement'] for c in updated['components']] == [c['placement'] for c in design['components']]
    text = pp_eda.save_board(updated)
    restored = pp_eda.load_board(text, project)['design']
    assert restored['board']['tracks'] == design['board']['tracks']
    assert restored['board']['vias'] == design['board']['vias']
    path.write_text(text, encoding='utf8')
    library_table(path.parent, updated, [ROOT / p for p in config['libraries']])
    print('Updated BOM, reference labels and library table:', path)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--experimental', action='store_true')
    args = parser.parse_args()
    sync(ROOT / 'eda/examples/mc00_rotary_oled' / ('workflow-experimental.json' if args.experimental else 'workflow.json'))
