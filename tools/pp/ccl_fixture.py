"""Generate reviewed CCL extended-input, mixed-bus timer and EIC routes."""
import json
import hashlib
from pathlib import Path
from .board_modes import load as load_modes
from .board_facts import load as load_facts
from .gpio_fixture import eic_pull_plan
from .identity_fixture import dsu_identity_plan
from .analog_fixture import ccl_observer_routes


def ccl_extended_plan(board,revision,root,header,*,prepared_text=None,require_timer_observer=False):
    root=Path(root);review=load_modes(board,revision,root)
    if not review or not review['applicable']:raise ValueError('CCL extended fixture needs an exact-revision source review')
    expected={'CCL':('ccl_u2225','2.0.0'),'EIC':('eic_u2254','3.1.0'),'EVSYS':('evsys_u2256','1.0.2'),'GCLK':('gclk_u2122','1.1.2'),'MCLK':('mclk_u2234','2.0.0')}
    expected.update({f'TC{n}':('tc_u2249','3.0.0') for n in range(8)});bindings={}
    for name,signature in expected.items():
        b=review['plans'].get(name,{}).get('peripheral_binding',{})
        if (b.get('ip'),b.get('ip_version'))!=signature:raise ValueError('CCL extended fixture needs reviewed compatible '+name)
        bindings[name]=b
    ccl=bindings['CCL'];modes={m['id'] for m in review['plans']['CCL']['modes']}
    port=review['plans'].get('PORT',{}).get('peripheral_binding',{})
    if (port.get('ip'),port.get('ip_version'))!=('port_u2210','3.1.0'):raise ValueError('CCL event source monitor needs reviewed PORT')
    bindings['PORT']=port
    if ccl['params'].get('LUT_NUM')!='4' or ccl['params'].get('SEQ_NUM')!='2' or not {'tc-alt-alt2-routing','event-sync-vs-async','mask-link-feedback'}<=modes:
        raise ValueError('CCL extended input geometry/modes need review')
    gpio=eic_pull_plan(board,header,root,prepared_text=prepared_text)
    facts=load_facts(board,root);outputs=ccl_observer_routes(ccl,facts,reserved=[gpio['pad']])
    reserved={gpio['pad']}|{o['pad'] for o in outputs}
    monitors=sorted(p for p in facts['unloaded_edge_gpio_candidates'] if p.startswith('PA') and p not in reserved)
    if not monitors:raise ValueError('CCL needs a free independent PORT event source monitor')
    monitor=monitors[0];port_users=[u for u in port['events']['users'] if u['name']=='PORT_EV_0']
    timer_pads=[p for p in bindings['TC4']['pin_options'] if p['group']=='WO' and p['index']==0 and p['pad'].startswith('PA')
                and p['pad'] in facts['unloaded_edge_gpio_candidates'] and p['pad'] not in reserved|{monitor}]
    timer_pad=min(timer_pads,key=lambda p:p['pad']) if timer_pads else None
    if require_timer_observer and timer_pad is None:raise ValueError('CCL ALT2 diagnostic needs a reviewed free TC4 WO0 observation pad')
    if len(port_users)!=1:raise ValueError('Missing exact PORT event source monitor user')
    generators=[e for e in bindings['EIC']['events']['generators'] if e['name']==f'EIC_EXTINT_{gpio["extint"]}']
    users=[]
    for n in range(4):
        selected=[u for u in ccl['events']['users'] if u['name']==f'CCL_LUTIN_{n}']
        if len(selected)!=1:raise ValueError('Missing exact named LUT event user')
        users.append(selected[0])
    if len(generators)!=1:raise ValueError('Missing exact named EIC event generator')
    d=json.loads((root/'devices'/(review['spec']['device']+'.json')).read_text());mi=next(i for i in d['instances'] if i['name']=='MCLK')
    regs={q['name']:q for v in d['ips'][mi['ip']]['views'] for q in v['registers']};gates={};bus_masks={n:0 for n in ['APBAMASK','APBBMASK','APBCMASK','APBDMASK']};pac_masks=[0]*4
    for name in ['CCL','EIC','EVSYS','PORT']+[f'TC{n}' for n in range(8)]:
        b=bindings[name];reg={'HPB0':'APBAMASK','HPB1':'APBBMASK','HPB2':'APBCMASK','HPB3':'APBDMASK'}.get(b['bus'])
        fields=[f for f in regs.get(reg,{}).get('fields',[]) if f['name'].rstrip('_')==name]
        if len(fields)!=1 or not 0<=b['pac_id']<128:raise ValueError('Missing reviewed bus/PAC gate for '+name)
        mask=fields[0]['mask'];gates[name]=dict(register=reg,mask=mask);bus_masks[reg]|=mask;pac_masks[b['pac_id']//32]|=1<<(b['pac_id']%32)
    if any(bindings[f'TC{n}']['params'].get('CC_NUM')!='2' or bindings[f'TC{n}']['params'].get('OW_NUM')!='2' for n in range(8)):
        raise ValueError('Adapt CCL timer stimulus geometry')
    policy=review['spec']['fixture_routes']['internal_freqm'];slow_gen=2
    if int(bindings['GCLK']['params']['GEN_NUM'])<=slow_gen or policy['divider_bits'][slow_gen]<6:raise ValueError('CCL needs a reviewed non-core divider slot')
    gi=next(i for i in d['instances'] if i['name']=='GCLK');greg=next(q for v in d['ips'][gi['ip']]['views'] for q in v['registers'] if q['name']=='GENCTRL')
    ulp=next(v['value'] for f in greg['fields'] if f['name']=='SRC' for v in f['values'] if v['name']=='OSCULP32K')
    identity=dsu_identity_plan(board,revision,root);channels=sorted({bindings[n]['gclk_core'] for n in ['CCL','EIC']+[f'TC{k}' for k in range(8)]})
    if any(type(n) is not int or n<0 for n in channels):raise ValueError('Missing exact core clock channel')
    return dict(schema='pp-ccl-extended-plan/1',board=board,device=review['spec']['device'],revision=revision,identity=identity,mode_plan=identity['mode_plan'],bindings=bindings,gpio=gpio,outputs=outputs,lut_observers=[0,1,2,2],
        event_generator=generators[0],event_users=users,source_monitor=dict(pad=monitor,group=0,pin=int(monitor[2:]),user=port_users[0]),bus_gates=gates,bus_masks=bus_masks,pac_masks=pac_masks,clock_channels=channels,
        timer_waveform_observer=dict(**timer_pad,port_group=0,pin=int(timer_pad['pad'][2:])) if timer_pad else None,
        slow_clock=dict(generator=slow_gen,source='OSCULP32K',source_value=ulp,nominal_hz=32768,divider=32,nominal_output_hz=1024),
        expected_line=f'ccl-extended: timers=8 source={gpio["pad"]}/EXTINT{gpio["extint"]} event={generators[0]["index"]} monitor={monitor} users='+','.join(str(u['index']) for u in users),
        scope='Owned initialized timers, EIC pull-only stimulus, all CCL input routes and safe outputs; bounded functional/event-pulse checks, not complete CCL/TC/EIC/EVSYS, exact phase/latency/PVT or electrical qualification.')


def write_ccl_extended_header(plan,destination):
    b=plan['bindings'];gpio=plan['gpio'];slow=plan['slow_clock']
    lines=['/* Generated exact reviewed CCL/timer/EIC routes. */','#ifndef PP_CCL_EXTENDED_PLAN_H','#define PP_CCL_EXTENDED_PLAN_H','#define PP_CCL_EXTENDED_PLAN_PRESENT 1']
    probe=plan['timer_waveform_observer'];lines.append(f'#define PP_CCL_TC4_OBSERVER_PRESENT {1 if probe else 0}')
    if probe:lines += [f'#define PP_CCL_TC4_OBSERVER_GROUP {probe["port_group"]}U',f'#define PP_CCL_TC4_OBSERVER_PIN {probe["pin"]}U',f'#define PP_CCL_TC4_OBSERVER_PMUX {probe["pmux"]}U']
    for name in ['CCL','EIC','EVSYS','PORT']+[f'TC{n}' for n in range(8)]:
        x=b[name];gate=plan['bus_gates'][name]
        lines += [f'_Static_assert({name}_BASE_ADDRESS == {hex(x["base"])}U && {name}_INSTANCE_ID == {x["pac_id"]}, "{name} SDK binding changed");',
          f'_Static_assert(MCLK_{gate["register"]}_{name}_Msk == {hex(gate["mask"])}U, "{name} bus gate changed");']
        if name not in ['EVSYS','PORT']:lines.append(f'_Static_assert({name}_GCLK_ID == {x["gclk_core"]}, "{name} clock changed");')
    for n in range(4):lines.append(f'_Static_assert(EVENT_ID_USER_CCL_LUTIN_{n} == {plan["event_users"][n]["index"]}, "CCL event user changed");')
    lines.append(f'_Static_assert(EVENT_ID_USER_PORT_EV_0 == {plan["source_monitor"]["user"]["index"]}, "PORT source monitor user changed");')
    lines += [f'_Static_assert(EVENT_ID_GEN_EIC_EXTINT_{gpio["extint"]} == {plan["event_generator"]["index"]}, "EIC event changed");',
      f'_Static_assert(GCLK_GENCTRL_SRC_OSCULP32K_Val == {slow["source_value"]}, "CCL slow clock source changed");',
      f'#define PP_CCL_INPUT_GROUP {gpio["group"]}U',f'#define PP_CCL_INPUT_PIN {gpio["pin"]}U',f'#define PP_CCL_INPUT_EXTINT {gpio["extint"]}U',
      f'#define PP_CCL_EIC_CONFIG EIC_REGS->EIC_CONFIG{gpio["extint"]//8}',
      f'#define PP_CCL_EIC_HIGH (EIC_CONFIG0_SENSE0_HIGH_Val << {4*(gpio["extint"]%8)})',
      f'#define PP_CCL_EVENT_GENERATOR {plan["event_generator"]["index"]}U',f'#define PP_CCL_SLOW_GENERATOR {slow["generator"]}U',
      f'#define PP_CCL_MONITOR_PIN {plan["source_monitor"]["pin"]}U',f'#define PP_CCL_MONITOR_USER {plan["source_monitor"]["user"]["index"]}U',
      '#define PP_CCL_EXTENDED_LINE '+json.dumps(plan['expected_line']),
      'static tc_registers_t *const pp_ccl_timers[8] = {'+','.join(f'TC{n}_REGS' for n in range(8))+'};',
      'static const unsigned char pp_ccl_channels[] = {'+','.join(map(str,plan['clock_channels']))+'};',
      'static const unsigned char pp_ccl_users[4] = {'+','.join(str(u['index']) for u in plan['event_users'])+'};',
      'static const unsigned char pp_ccl_observers[4] = {0,1,2,2};',
      'static const struct { unsigned char group,pin,pmux; } pp_ccl_outputs[3] = {']
    lines += [f'    {{{p["group"]},{p["pin"]},{p["pmux"]}}},' for p in plan['outputs']]
    lines += ['};','static const uint32_t pp_ccl_bus_masks[4] = {'+','.join(hex(v)+'U' for v in plan['bus_masks'].values())+'};',
      'static const uint32_t pp_ccl_pac_masks[4] = {'+','.join(hex(v)+'U' for v in plan['pac_masks'])+'};','#endif','']
    Path(destination).write_text('\n'.join(lines),encoding='utf8')


def ccl_logic_plan(board,revision,root):
    """Three independent internal sources per LUT, and unloaded outputs."""
    root=Path(root);review=load_modes(board,revision,root)
    if not review or not review['applicable']:raise ValueError('CCL logic needs an exact-revision source review')
    expected={'CCL':('ccl_u2225','2.0.0'),'PORT':('port_u2210','3.1.0'),
              'GCLK':('gclk_u2122','1.1.2'),'MCLK':('mclk_u2234','2.0.0')}
    expected.update({f'TC{n}':('tc_u2249','3.0.0') for n in range(5)})
    expected.update({f'TCC{n}':('tcc_u2213','4a0') for n in range(3)})
    bindings={}
    for name,signature in expected.items():
        b=review['plans'].get(name,{}).get('peripheral_binding',{})
        if (b.get('ip'),b.get('ip_version'))!=signature:raise ValueError('CCL logic needs reviewed compatible '+name)
        bindings[name]=b
    ccl=bindings['CCL'];modes={m['id'] for m in review['plans']['CCL']['modes']}
    if ccl['params'].get('LUT_NUM')!='4' or ccl['params'].get('SEQ_NUM')!='2' or not {'truth-all-luts','seq-dff-latch','seq-jk-rs-valid'}<=modes:
        raise ValueError('CCL logic geometry/modes need review')
    if [bindings[f'TCC{n}']['params'].get('CC_NUM') for n in range(3)]!=['4','2','2'] or [bindings[f'TCC{n}']['params'].get('OW_NUM') for n in range(3)]!=['8','4','2']:
        raise ValueError('CCL TCC repeat/channel routes need review')
    if any(bindings[f'TC{n}']['params'].get('CC_NUM')!='2' for n in range(5)):raise ValueError('CCL TC stimulus geometry changed')
    facts=load_facts(board,root)
    if not facts:raise ValueError('CCL logic needs reviewed board/package loads')
    outputs=ccl_observer_routes(ccl,facts)
    device=json.loads((root/'devices'/(review['spec']['device']+'.json')).read_text())
    mi=next(i for i in device['instances'] if i['name']=='MCLK')
    regs={r['name']:r for v in device['ips'][mi['ip']]['views'] for r in v['registers']}
    owned=['CCL','PORT']+[f'TC{n}' for n in range(5)]+[f'TCC{n}' for n in range(3)]
    gates={};masks={n:0 for n in ['APBAMASK','APBBMASK','APBCMASK','APBDMASK']};pac=[0]*4
    for name in owned:
        b=bindings[name];reg={'HPB0':'APBAMASK','HPB1':'APBBMASK','HPB2':'APBCMASK','HPB3':'APBDMASK'}.get(b['bus'])
        fields=[f for f in regs.get(reg,{}).get('fields',[]) if f['name'].rstrip('_')==name]
        if len(fields)!=1:raise ValueError('Missing CCL bus gate for '+name)
        gates[name]=dict(register=reg,mask=fields[0]['mask']);masks[reg]|=fields[0]['mask']
    for b in bindings.values():
        if not 0<=b['pac_id']<128:raise ValueError('Invalid CCL fixture PAC binding')
        pac[b['pac_id']//32]|=1<<(b['pac_id']%32)
    channels=sorted({bindings[n]['gclk_core'] for n in owned if n!='PORT'})
    if any(type(c) is not int or c<0 for c in channels):raise ValueError('Missing CCL core clock')
    policy=review['spec']['fixture_routes']['internal_freqm']
    if int(bindings['GCLK']['params']['GEN_NUM'])<=2 or policy['divider_bits'][2]<6:raise ValueError('CCL needs a reviewed spare divider')
    identity=dsu_identity_plan(board,revision,root)
    return dict(schema='pp-ccl-logic-plan/1',board=board,device=review['spec']['device'],revision=revision,identity=identity,
        bindings=bindings,bus_gates=gates,bus_masks=masks,pac_masks=pac,clock_channels=channels,slow_generator=2,
        outputs=outputs,lut_observers=[0,1,2,2],tcc_channels=[4,2,2],
        stimuli=[dict(lut=n,insel=[6,7,8],tc=n,alttc=n+1,tcc=n%3,tcc_wo=2,tcc_cc=2%[4,2,2][n%3]) for n in range(4)],
        facts_sha256=hashlib.sha256((root/'tools/pp_web/boards'/board/'qualification.json').read_bytes()).hexdigest(),
        mode_plan=identity['mode_plan'],source='DS60001632H pp.891-895,901: TC/ALTTC/TCC, full truth and defined sequencer tables',
        expected_line='ccl-logic: LUTs=4 pairs=2 inputs=TCn,TCn+1,TCCn%3.WO2 outputs='+','.join(p['pad'] for p in outputs)+'; LUT3 via LINK2',
        scope='8192 truth observations with independent internal inputs and masked/disabled controls; defined two-pair sequencer vectors and bounded JK toggling. No ALT2, loaded input pins, full clock/phase/standby/electrical qualification.')


def write_ccl_logic_header(plan,destination):
    lines=['/* Generated reviewed CCL logic routes. */','#ifndef PP_CCL_LOGIC_PLAN_H','#define PP_CCL_LOGIC_PLAN_H']
    for name,b in plan['bindings'].items():
        lines.append(f'_Static_assert({name}_BASE_ADDRESS == {hex(b["base"])}U && {name}_INSTANCE_ID == {b["pac_id"]}, "{name} binding changed");')
        if name in plan['bus_gates']:
            g=plan['bus_gates'][name];lines.append(f'_Static_assert(MCLK_{g["register"]}_{name}_Msk == {hex(g["mask"])}U, "{name} bus changed");')
        if b['gclk_core']>=0:lines.append(f'_Static_assert({name}_GCLK_ID == {b["gclk_core"]}, "{name} clock changed");')
    lines+=['_Static_assert(CCL_LUT_NUM == 4 && CCL_SEQ_NUM == 2, "CCL geometry changed");',
        '#define PP_CCL_LOGIC_LINE '+json.dumps(plan['expected_line']),f'#define PP_CCL_LOGIC_SLOW {plan["slow_generator"]}U',
        'static tc_registers_t *const logic_tc[5] = {'+','.join(f'TC{n}_REGS' for n in range(5))+'};',
        'static tcc_registers_t *const logic_tcc[3] = {TCC0_REGS,TCC1_REGS,TCC2_REGS};',
        'static const unsigned char logic_tcc_cc[3] = {4,2,2};',
        'static const unsigned char logic_channels[] = {'+','.join(map(str,plan['clock_channels']))+'};',
        'static const uint32_t logic_buses[4] = {'+','.join(hex(v)+'U' for v in plan['bus_masks'].values())+'};',
        'static const uint32_t logic_pac[4] = {'+','.join(hex(v)+'U' for v in plan['pac_masks'])+'};',
        'static const struct { unsigned char group,pin,pmux; } logic_outputs[3] = {']
    lines += [f'{{{p["group"]},{p["pin"]},{p["pmux"]}}},' for p in plan['outputs']]
    lines += ['};','#endif',''];Path(destination).write_text('\n'.join(lines),encoding='utf8')
