"""Check declared pull-stimulus pins against exact package, mux and board loads."""
import hashlib
import json
from pathlib import Path
import re

from .board_facts import load as load_facts


def eic_pull_plan(board, header, root, *, prepared_text=None):
    root=Path(root)
    facts=load_facts(board,root)
    if facts is None: return None  # Legacy boards retain their current paths.
    text=Path(header).read_text(encoding='utf8') if prepared_text is None else prepared_text
    def constant(name):
        m=re.search(r'^#define\s+'+name+r'\s+(\d+)[uU]?\s*(?:/\*.*)?$',text,re.M)
        if not m: raise ValueError('EIC fixture needs a literal '+name+' declaration')
        return int(m[1])
    group=re.search(r'^#define\s+TEST_PIN_GROUP\s+\(&PORT_REGS->GROUP\[(\d+)\]\)',text,re.M)
    if not group: raise ValueError('EIC fixture needs an explicit PORT group')
    group=int(group[1]);pin=constant('TEST_PIN');extint=constant('TEST_EXTINT')
    if not 0<=group<=2 or not 0<=pin<32 or not 0<=extint<16:
        raise ValueError('EIC fixture needs a supported GPIO and EXTINT0..15')
    pad=f'P{chr(ord("A")+group)}{pin:02d}'
    if pad not in facts['unloaded_edge_gpio_candidates']:
        loads=[c['id'] for c in facts['connections'] if pad in c['pads']]
        raise ValueError(f'{pad} is not a reviewed unloaded pull-stimulus pin; board connections: {loads}')
    catalog=json.loads((root/'tools/pp_web/boards'/board/'board.json').read_text(encoding='utf8'))
    device_path=root/'devices'/(catalog['device']+'.json');device=json.loads(device_path.read_text(encoding='utf8'))
    matches=[s for s in device['signals'] if s['instance']=='EIC' and s['pad']==pad and s['group']=='EXTINT'
             and s['index']==extint and s['pmux']==0 and s['function']=='A']
    if len(matches)!=1: raise ValueError('The selected GPIO must bind the exact function-A EIC EXTINT')
    if constant('PP_GPIO_TEST_ROUTE_REPORT')!=1:
        raise ValueError('Reviewed EIC fixtures must report their actual route in firmware')
    generators=[e for e in device.get('events',{}).get('generators',[]) if e['instance']=='EIC']
    return dict(schema='pp-eic-pull-plan/1',board=board,device=catalog['device'],pad=pad,group=group,pin=pin,
                extint=extint,pmux=0,board_connections=[],descriptor_sha256=hashlib.sha256(device_path.read_bytes()).hexdigest(),
                qualification_facts_sha256=hashlib.sha256((root/'tools/pp_web/boards'/board/'qualification.json').read_bytes()).hexdigest(),
                header_sha256=hashlib.sha256(Path(header).read_bytes() if prepared_text is None else text.encode('utf8')).hexdigest(),eic_event_generators=generators,
                expected_line=f'fixture-eic: group=0x{group:X} pin=0x{pin:02X} extint=0x{extint:X}',
                scope='Reviewed unloaded pin for pull-only digital EIC/EVSYS stimulus; not electrical, full EIC or full EVSYS qualification.')


def select_eic_pull_pin(board,header,root,pad):
    root=Path(root)
    facts=load_facts(board,root)
    if facts is None: raise ValueError('A pin override requires reviewed exact-board wiring facts')
    if pad not in facts['unloaded_edge_gpio_candidates']:
        raise ValueError('Choose a reviewed unloaded GPIO for the EIC pin override')
    catalog=json.loads((root/'tools/pp_web/boards'/board/'board.json').read_text(encoding='utf8'))
    d=json.loads((root/'devices'/(catalog['device']+'.json')).read_text(encoding='utf8'))
    matches=[s for s in d['signals'] if s['instance']=='EIC' and s['pad']==pad and s['group']=='EXTINT'
             and s['pmux']==0 and s['function']=='A' and 0<=s['index']<16]
    if len(matches)!=1 or not re.fullmatch(r'P[A-C][0-9]{2}',pad):
        raise ValueError('Selected pin needs one supported function-A EIC binding')
    group=ord(pad[1])-ord('A');pin=int(pad[2:]);line=matches[0]['index']
    text=Path(header).read_text(encoding='utf8')
    replacements=dict(TEST_PIN_GROUP=f'(&PORT_REGS->GROUP[{group}])',TEST_PIN=f'{pin}U',TEST_EXTINT=f'{line}U')
    for name,value in replacements.items():
        text,count=re.subn(r'^#define[ \t]+'+name+r'[ \t]+[^\n]*',f'#define {name} {value}',text,flags=re.M)
        if count!=1: raise ValueError('Cannot override an ambiguous '+name+' declaration')
    plan=eic_pull_plan(board,header,root,prepared_text=text)
    plan['prepared_header']=text
    plan['source_header_sha256']=hashlib.sha256(Path(header).read_bytes()).hexdigest()
    return plan
