# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Validate and expand reviewed per-IP mode plans for an exact board/device.

This seeds prospective work. A reviewed plan never supplies a passing test.
"""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re


def load(board_id, revision=None, root=None):
    def need(condition,message):
        if not condition: raise ValueError(message)

    need(isinstance(board_id,str) and re.fullmatch('[a-z0-9][a-z0-9_-]{0,127}',board_id),'Use an exact board catalog ID')
    if root is None:
        from tools import store
        folder=store.board(board_id)
        need(folder is not None,'Board is not installed')
    else:
        root=Path(root)
        folder=root/'tools/pp_web/boards'/board_id
    board=json.loads((folder/'board.json').read_text(encoding='utf8'))
    name=board.get('qualification_mode_plan')
    if name is None: return None
    need(name=='mode-plan.json','Mode plan must use the local mode-plan.json file')
    device=board.get('device','')
    need(re.fullmatch('[a-z0-9_-]+',device),'Invalid catalog device')
    descriptor_path=root/'devices'/(device+'.json') if root is not None else store.path('devices/'+device+'.json')
    descriptor_bytes=descriptor_path.read_bytes();descriptor=json.loads(descriptor_bytes)
    path=folder/name;spec=json.loads(path.read_text(encoding='utf8'))
    need(spec.get('schema')=='pp-board-mode-plan/1' and spec.get('board')==board_id and spec.get('device')==device,
         'Mode plan must name the exact board/device')
    need(spec.get('descriptor_sha256')==hashlib.sha256(descriptor_bytes).hexdigest(),'Device descriptor changed; review the mode plan')
    revisions=spec.get('revisions',[])
    need(revisions and len(set(revisions))==len(revisions) and all(type(r) is int and r in descriptor['core'].get('revisions',{}).values() for r in revisions),
         'Mode plan requires declared exact-device revisions')
    sources=spec.get('sources',[]);source_ids={s.get('id') for s in sources}
    need(sources and len(source_ids)==len(sources) and all(isinstance(s.get('id'),str) and s['id'] and s.get('document') and re.fullmatch('[a-f0-9]{64}',s.get('sha256','')) for s in sources),
         'Mode-plan sources need unique IDs and SHA-256 fingerprints')
    instances={i['name']:i for i in descriptor['instances']};plans={}
    families=spec.get('families',[])
    # Full-board reviews can exceed 16 distinct IP families; retain a bound
    # large enough for the complete 53-instance first-board inventory.
    need(families and len(families)<=64,'Supply a bounded reviewed family list')
    for family in families:
        modes=family.get('modes',[])
        need(modes and len({m.get('id') for m in modes})==len(modes),'Every family needs unique nonempty mode IDs')
        for mode in modes:
            need(re.fullmatch('[a-z0-9][a-z0-9-]{0,95}',mode.get('id','')) and isinstance(mode.get('scope'),str) and mode['scope'].strip() and
                 isinstance(mode.get('acceptance'),list) and mode['acceptance'] and all(isinstance(c,str) and c.strip() for c in mode['acceptance']) and
                 isinstance(mode.get('next_action'),str) and mode['next_action'].strip() and isinstance(mode.get('sources'),list) and
                 mode['sources'] and set(mode['sources'])<=source_ids and mode.get('status')=='todo',
                 'A mode plan needs prospective acceptance, sources and a concrete next action; it cannot claim passes')
            requirements=mode.get('requires_params',{})
            need(isinstance(requirements,dict) and all(isinstance(k,str) and k and isinstance(v,str) and v for k,v in requirements.items()),
                 'Optional mode capabilities require named exact-instance parameter values')
        targets=family.get('instances',[])
        expected={i['name'] for i in descriptor['instances'] if i['ip']==family['ip'] and i.get('ip_version')==family['ip_version']}
        need(targets and len(set(targets))==len(targets) and set(targets)==expected,'A family review must account for every matching exact-device instance')
        for name in targets:
            need(name not in plans,'An instance appears in more than one reviewed family')
            instance=instances[name]
            instance_modes=deepcopy(modes)
            for mode in instance_modes:
                requirements=mode.get('requires_params',{})
                need(all(k in instance.get('params',{}) for k in requirements),'Mode capability parameter is absent from the descriptor')
                if requirements:
                    mode['applicability']=dict(feature_present=all(instance['params'][k]==v for k,v in requirements.items()),
                        observed_params={k:instance['params'][k] for k in requirements},
                        absent_action='Verify the documented instance reduction/reserved controls and absence behavior; do not run or claim the unavailable feature. This descriptor result is not passing evidence.')
            pins=[dict(pad=s['pad'],function=s['function'],pmux=s['pmux'],group=s['group'],index=s['index'])
                  for s in descriptor.get('signals',[]) if s['instance']==name and s.get('pmux',-1)>=0]
            plans[name]=dict(modes=instance_modes,mode_plan_reviewed=True,
                             mode_sources=deepcopy(sources),mode_plan_ref=dict(path=f'tools/pp_web/boards/{board_id}/mode-plan.json',sha256=hashlib.sha256(path.read_bytes()).hexdigest()),
                             peripheral_binding=dict(ip=instance['ip'],ip_version=instance.get('ip_version'),base=instance['base'],
                                 alias=deepcopy(instance.get('alias')),bus=instance.get('bus'),pac_id=instance.get('pac_id'),flags=deepcopy(instance.get('flags',[])),
                                 params=deepcopy(instance.get('params',{})),events={k:[deepcopy(e) for e in rows if e['instance']==name] for k,rows in descriptor.get('events',{}).items()},
                                 irq=instance.get('irq'),gclk_core=instance.get('gclk_core'),gclk_slow=instance.get('gclk_slow'),
                                 dma_triggers=[t for t in descriptor.get('dmac_triggers',[]) if t['instance']==name],pin_options=pins),
                             fixture_policy=deepcopy(spec.get('fixture_policy',[])),
                             qualification_note='Reviewed prospective plan only. Every mode still requires scoped evidence; pin options are mux possibilities, not unloaded or electrically qualified paths.')
    return dict(path=path,spec=spec,applicable=revision in revisions if type(revision) is int else False,plans=plans)
