"""Reviewed internal DAC/AC/CCL qualification routes, without hardware I/O."""
import hashlib
import json
from pathlib import Path
from .board_modes import load as load_modes
from .board_facts import load as load_facts
from .identity_fixture import dsu_identity_plan


def ccl_observer_routes(binding,facts,reserved=()):
    """Free outputs0..2; four-LUT callers observe LUT3 through LINK into2."""
    free=set(facts['unloaded_edge_gpio_candidates'])-set(reserved);outputs=[]
    for lut in range(3):
        choices=sorted([p for p in binding['pin_options'] if p['group']=='OUT' and p['index']==lut and p['pad'] in free],key=lambda p:p['pad'])
        if not choices:raise ValueError('No reviewed unloaded observation output for LUT'+str(lut))
        pin=choices[0];outputs.append(dict(lut=lut,pad=pin['pad'],group=ord(pin['pad'][1])-ord('A'),pin=int(pin['pad'][2:]),pmux=pin['pmux']))
    if len({p['pad'] for p in outputs})!=3:raise ValueError('Observation output pads must be independent')
    return outputs


def analog_logic_plan(board,revision,root):
    root=Path(root);review=load_modes(board,revision,root)
    if not review or not review['applicable']:
        raise ValueError('Analog logic fixture needs an exact-revision source review')
    bindings={}
    for name,ip,version in [('AC','ac_u2245','1.1.1'),('DAC','dac_u2214','2.1.0'),('CCL','ccl_u2225','2.0.0')]:
        p=review['plans'].get(name,{});b=p.get('peripheral_binding',{})
        if (b.get('ip'),b.get('ip_version'))!=(ip,version):
            raise ValueError('Analog logic fixture needs reviewed compatible '+name)
        if b.get('bus')!='HPB2' or type(b.get('pac_id')) is not int or not 64<=b['pac_id']<96 or b.get('gclk_core',-1)<0:
            raise ValueError('Adapt analog logic fixture to reviewed APBC/PAC/GCLK binding')
        bindings[name]=b
    ac,dac,ccl=(bindings[n] for n in ['AC','DAC','CCL'])
    if ac['params'].get('NUM_CMP')!='4' or ac['params'].get('PAIRS')!='2' or ccl['params'].get('LUT_NUM')!='4' or ccl['params'].get('SEQ_NUM')!='2':
        raise ValueError('Adapt analog logic fixture to four comparators/four LUTs/two pairs')
    modes={n:{m['id'] for m in review['plans'][n]['modes']} for n in bindings}
    if not {'vdd-scalers','dac-internal-reference'}<=modes['AC'] or not {'ac-input-routing','mask-link-feedback'}<=modes['CCL'] or 'ptc-event-metadata' not in modes['DAC']:
        raise ValueError('Review internal analog/logic paths and the PTC metadata conflict first')
    start=[e for e in dac['events']['users'] if e['name']=='DAC_START']
    if len(start)!=1 or start[0]['index']!=36 or dac['params'].get('DMAC_ID_EMPTY')!='45':
        raise ValueError('Adapt analog fixture to exact named DAC_START/EMPTY binding; PTC_STCONV is not DAC')
    facts=load_facts(board,root)
    if not facts:raise ValueError('Analog logic outputs need reviewed board load/package facts')
    outputs=ccl_observer_routes(ccl,facts)
    identity=dsu_identity_plan(board,revision,root)
    line='analog-logic: comparators=4 luts=4 observer_pads='+','.join(p['pad'] for p in outputs)
    return dict(schema='pp-analog-logic-plan/1',board=board,device=review['spec']['device'],revision=revision,identity=identity,
        mode_plan=identity['mode_plan'],bindings=bindings,outputs=outputs,lut_observers=[0,1,2,2],lut3_observer=dict(lut=2,input=0,source='LINK',next_lut=3),
        named_dac_start=start[0],excluded_dac_users=[e for e in dac['events']['users'] if e['name']!='DAC_START'],
        facts=dict(path=f'tools/pp_web/boards/{board}/qualification.json',sha256=hashlib.sha256((root/'tools/pp_web/boards'/board/'qualification.json').read_bytes()).hexdigest()),
        expected_line=line,scope='Internal DAC IOEN only, four independent VSCALE/CMP states and all12 AC-to-LUT input routes with safe output observations; no analog accuracy/PVT, complete modes or electrical qualification.')


def write_analog_logic_header(plan,destination):
    lines=['/* Generated source-reviewed internal analog/logic fixture. */','#ifndef PP_ANALOG_LOGIC_PLAN_H','#define PP_ANALOG_LOGIC_PLAN_H','#define PP_ANALOG_LOGIC_PLAN_PRESENT 1']
    for name,b in plan['bindings'].items():
        lines += [f'_Static_assert({name}_BASE_ADDRESS == {hex(b["base"])}U, "{name} SDK base changed");',
            f'_Static_assert({name}_INSTANCE_ID == {b["pac_id"]}, "{name} SDK PAC changed");',
            f'_Static_assert({name}_GCLK_ID == {b["gclk_core"]}, "{name} SDK clock changed");',
            f'#define PP_LOGIC_{name}_CLOCK {b["gclk_core"]}U',
            f'#define PP_LOGIC_{name}_BUS_MASK {hex(1<<(b["pac_id"]-64))}U',
            f'_Static_assert(MCLK_APBCMASK_{name}_Msk == PP_LOGIC_{name}_BUS_MASK, "{name} SDK bus clock changed");']
    lines += ['_Static_assert(AC_NUM_CMP == 4 && AC_PAIRS == 2, "AC geometry changed");',
        '_Static_assert(CCL_LUT_NUM == 4 && CCL_SEQ_NUM == 2, "CCL geometry changed");',
        '#define PP_ANALOG_LOGIC_LINE '+json.dumps(plan['expected_line']),
        'static const struct { unsigned char group,pin,pmux; } pp_logic_outputs[3] = {']
    lines += [f'    {{{p["group"]},{p["pin"]},{p["pmux"]}}}, /* {p["pad"]}: LUT{p["lut"]} */' for p in plan['outputs']]
    lines += ['};','static const unsigned char pp_logic_observer[4] = {'+','.join(map(str,plan['lut_observers']))+'};','#endif','']
    Path(destination).write_text('\n'.join(lines),encoding='utf8')


def ac_pin_plan(board,revision,root):
    root=Path(root);review=load_modes(board,revision,root)
    if not review or not review['applicable'] or 'AC' not in review['plans']:
        raise ValueError('AC pin fixture needs an exact-revision source review')
    b=review['plans']['AC']['peripheral_binding'];facts=load_facts(board,root)
    if (b.get('ip'),b.get('ip_version'))!=('ac_u2245','1.1.1'):
        raise ValueError('AC pin fixture needs a compatible reviewed IP')
    if not facts:raise ValueError('AC pin fixture needs reviewed board load/package facts')
    free=set(facts['unloaded_edge_gpio_candidates']);pins=b['pin_options'];inputs=[]
    for n in range(2):
        choices=[p for p in pins if p['group']=='AIN' and p['index']==n and p['pad'] in free]
        if not choices or choices[0]['pad']!=f'PA0{4+n}':raise ValueError('Adapt legacy AC stimulus to reviewed unloaded AIN0/1 PA04/05')
        inputs.append(choices[0]['pad'])
    outputs=sorted([p for p in pins if p['group']=='CMP' and p['index']==0 and p['pad'] in free and p['pad'].startswith('PA')],key=lambda p:p['pad'])
    if not outputs:raise ValueError('AC CMP0 needs a reviewed unloaded output fixture')
    output=outputs[0];analog={p['pad'] for p in pins if p['group']=='AIN'}
    candidates=sorted(p for p in free if p.startswith('PA') and p not in analog|{output['pad']})
    if not candidates:raise ValueError('AC event observer needs a reviewed unloaded PORTA pin')
    event=candidates[0];identity=dsu_identity_plan(board,revision,root)
    return dict(schema='pp-ac-pin-plan/1',board=board,device=review['spec']['device'],revision=revision,identity=identity,peripheral_binding=b,
        inputs=inputs,cmp0=dict(pad=output['pad'],pin=int(output['pad'][2:]),pmux=output['pmux']),event_output=dict(pad=event,pin=int(event[2:])),
        facts_sha256=hashlib.sha256((root/'tools/pp_web/boards'/board/'qualification.json').read_bytes()).hexdigest(),mode_plan=identity['mode_plan'],
        expected_line='ac-pins: inputs='+','.join(inputs)+' cmp0='+output['pad']+' event='+event,
        scope='Existing AC probe uses reviewed unloaded stimulus/CMP/event pads; no electrical or complete AC qualification.')


def write_ac_pin_header(plan,destination):
    b=plan['peripheral_binding'];lines=['/* Generated reviewed unloaded AC stimulus/observation routes. */','#ifndef PP_AC_PIN_PLAN_H','#define PP_AC_PIN_PLAN_H','#define PP_AC_PIN_PLAN_PRESENT 1',
      f'_Static_assert(AC_BASE_ADDRESS == {hex(b["base"])}U && AC_INSTANCE_ID == {b["pac_id"]}, "AC binding changed");',
      f'#define PP_AC_CMP0_PIN {plan["cmp0"]["pin"]}U',f'#define PP_AC_CMP0_PMUX {plan["cmp0"]["pmux"]}U',
      f'#define PP_AC_EVENT_PIN {plan["event_output"]["pin"]}U','#define PP_AC_PIN_LINE '+json.dumps(plan['expected_line']),'#endif','']
    Path(destination).write_text('\n'.join(lines),encoding='utf8')
