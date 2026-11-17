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
        '#define PP_CCL_LOGIC_APP '+json.dumps(plan.get('app','ccllogic')),
        '#define PP_CCL_LOGIC_LINE '+json.dumps(plan['expected_line']),f'#define PP_CCL_LOGIC_SLOW {plan["slow_generator"]}U',
        f'#define PP_CCL_LOGIC_DIVIDER {plan.get("slow_divider",32)}U',
        'static tc_registers_t *const logic_tc[5] = {'+','.join(f'TC{n}_REGS' for n in range(5))+'};',
        'static tcc_registers_t *const logic_tcc[3] = {TCC0_REGS,TCC1_REGS,TCC2_REGS};',
        'static const unsigned char logic_tcc_cc[3] = {4,2,2};',
        'static const unsigned char logic_channels[] = {'+','.join(map(str,plan['clock_channels']))+'};',
        'static const uint32_t logic_buses[4] = {'+','.join(hex(v)+'U' for v in plan['bus_masks'].values())+'};',
        'static const uint32_t logic_pac[4] = {'+','.join(hex(v)+'U' for v in plan['pac_masks'])+'};',
        'static const struct { unsigned char group,pin,pmux; } logic_outputs[3] = {']
    lines += [f'{{{p["group"]},{p["pin"]},{p["pmux"]}}},' for p in plan['outputs']]
    lines += ['};','#endif',''];Path(destination).write_text('\n'.join(lines),encoding='utf8')


def ccl_link_plan(board,revision,root):
    plan=ccl_logic_plan(board,revision,root)
    irq=plan['bindings']['TC4']['irq']
    if irq!={'line':24,'name':'TC4','input':0,'shared':False}:raise ValueError('CCL link wait guard needs reviewed dedicated TC4 IRQ24')
    review=load_modes(board,revision,Path(root))
    if 'mask-link-feedback' not in {m['id'] for m in review['plans']['CCL']['modes']}:raise ValueError('CCL routing acceptance needs review')
    cases=[]
    def packed(bits,width=1):return sum(v<<(width*i) for i,v in enumerate(bits))
    def case(name,kind,params,values):
        cases.append(dict(id=name,kind=kind,params=params,expected=[dict(lo=v,hi=v) if isinstance(v,int) else dict(lo=v[0],hi=v[1]) for v in values]))
    for selector in [0,1,2]:
        for n in range(4):
            for x in range(3):
                for invert in range(2):
                    a=invert;b=1-invert if selector==2 else invert
                    case(f'input-s{selector}-n{n}-x{x}-i{invert}',0,[n,x,invert,selector],
                         [packed([a,b,a,b,a,0,a,0,a,0])])
    for drive in range(4):
        for broken in range(4):
            for x in range(3):
                q=[0]*4
                for _ in range(4):q=[0 if n==broken else int(q[(n+1)%4] or n==drive) for n in range(4)]
                seen=sum(q[n]<<n for n in range(3))
                case(f'forced-loop-d{drive}-off{broken}-x{x}',1,[drive,broken,x,0],
                     [packed([7,seen,0,7,0,7,0],3)])
    for n in range(4):
        for x in range(3):
            for filtsel in range(3):
                for invert in range(2):
                    case(f'filter-link-n{n}-x{x}-f{filtsel}-i{invert}',2,[n,x,invert,filtsel],
                         [packed([invert,1-invert if filtsel==0 else invert,1-invert,invert]),(0,150)])
            for invert in range(2):
                case(f'edge-link-n{n}-x{x}-i{invert}',3,[n,x,invert,0],
                     [2|(invert<<4)|((1-invert)<<5)|(invert<<6),(214,274),(100,1500),(0,100)])
    for pair in range(2):
        for mode in range(1,5):
            for x in range(3):
                for invert in range(2):
                    q=[0,0,1,1,0,1,0,1,0,1,0] if mode in [1,3] else [0,1,1,0,0,1,0,1,0,1,0]
                    expected=[0 if k in [8,10] else v^invert for k,v in enumerate(q)]
                    case(f'seq-link-p{pair}-m{mode}-x{x}-i{invert}',4,[pair,x,invert,mode],[packed(expected)])
    for kind in [5,6]:
        for pair in range(2):
            for x in range(3):
                for filtsel in range(3):
                    own=[0,1,1,1,1,1,0,0,0] if kind==5 else [0,1,1,1,0,0,0,1,0,0]
                    other=[0,0,0,0,0,1,1,1,0] if kind==5 else [0,0,0,0,0,1,1,1,1,0]
                    planes=[(a<<pair)|(b<<(1-pair)) for a,b in zip(own,other,strict=True)]
                    values=[packed(planes,2)]
                    if kind==6 and pair==0:values.append(1) # raw odd OUT1; OUT3 is unbonded.
                    case(f'feedback-{"even" if kind==5 else "odd"}-p{pair}-x{x}-f{filtsel}',kind,[pair,x,0,filtsel],values)
    observations=sum(len(c['expected']) for c in cases)
    offset=0
    for c in cases:
        c['observation_start']=offset;offset+=len(c['expected']);c['observation_end']=offset
    plan.update(schema='pp-ccl-link-plan/1',app='ccllink',cases=cases,observations=observations,slow_divider=8,
        expected_line=f'ccl-link: LUTs=4 pairs=2 cases={len(cases)} values={observations} outputs=PA07,PA11,PA25; OUT3 via LINK2',
        summary=f'ccllink: {len(cases)} route/tap/forced-loop cases and {observations} observations checked',
        source='DS60001632H pp.886-889,893-895,901: MASK zero, next-LUT/wrap after filter/edge/SEQ, own-pair SEQ feedback; bounded forced non-inverting loops. No unsupported oscillation result.',
        wait=dict(primary='TC4 MC0/GCLK0 DIV1024',primary_irq=24,deadman='SysTick CPU clock, 50ms periodic',
            source_cpu_hz=48000000,ccl_nominal_hz=4096,settle_us=2000,deadman_us=50000,periodic_sources_avoid_check_WFI_race=True),
        scope='Every LUT/input MASK/LINK/disabled-SEQ FEEDBACK, forced OR-loop disable/reset controls, source filter/edge/SEQ taps and both-pair feedback with independent stored/data states. WFI waits have primary/deadman controls; no full phase/clock/sleep/debug/electrical qualification.')
    plan['contract_sha256']=hashlib.sha256(json.dumps(cases,separators=(',',':')).encode()).hexdigest()
    return plan


def validate_ccl_link_plan(plan):
    if (plan.get('schema')!='pp-ccl-link-plan/1' or plan.get('app')!='ccllink' or
        (plan.get('board'),plan.get('device'),plan.get('revision'))!=('ev29g58a','pic32cm5164jh01048',2) or
        plan['outputs']!=[dict(lut=n,pad=f'PA{pin:02}',group=0,pin=pin,pmux=8) for n,pin in enumerate([7,11,25])] or plan['lut_observers']!=[0,1,2,2] or
        plan['bindings']['TC4']['irq']!={'line':24,'name':'TC4','input':0,'shared':False}):
        raise ValueError('Unreviewed CCL link fixture identity/routes/IRQ')
    cases=plan['cases'];offset=0;counts=[0]*7
    for c in cases:
        kind=c['kind'];p=c['params']
        if type(kind) is not int or not 0<=kind<7 or len(p)!=4 or any(type(v) is not int or v<0 for v in p):raise ValueError('Invalid CCL link case')
        a,b,v,d=p
        valid=(a<4 and b<3 and v<2 and d<3 if kind==0 else
               a<4 and b<4 and v<3 and d==0 if kind==1 else
               a<4 and b<3 and v<2 and (d<3 if kind==2 else d==0) if kind in [2,3] else
               a<2 and b<3 and v<2 and 1<=d<=4 if kind==4 else a<2 and b<3 and v==0 and d<3)
        count=2 if kind==2 or kind==6 and a==0 else 4 if kind==3 else 1
        if not valid or len(c['expected'])!=count or c['observation_start']!=offset:raise ValueError('Invalid CCL link case geometry')
        for e in c['expected']:
            if any(type(e[k]) is not int for k in ['lo','hi']) or not 0<=e['lo']<=e['hi']<=0xFFFFFFFF:raise ValueError('Invalid CCL link observation range')
        offset+=count;counts[kind]+=1
        if c['observation_end']!=offset:raise ValueError('Invalid CCL link observation span')
    if (counts!=[72,48,72,24,48,18,18] or offset!=453 or offset!=plan['observations'] or
        len({c['id'] for c in cases})!=300 or
        hashlib.sha256(json.dumps(cases,separators=(',',':')).encode()).hexdigest()!=plan['contract_sha256']):raise ValueError('CCL link contract changed')


def write_ccl_link_header(plan,destination):
    validate_ccl_link_plan(plan)
    write_ccl_logic_header(plan,destination)
    lines=['#ifndef PP_CCL_LINK_CASE_PLAN_H','#define PP_CCL_LINK_CASE_PLAN_H',
        '_Static_assert(TC4_IRQn == 24, "CCL wait IRQ changed");',
        '_Static_assert(CPU_CLOCK_HZ == 48000000U, "CCL wait clock changed");',
        f'#define PP_CCL_LINK_VALUES {plan["observations"]}U',
        '#define PP_CCL_LINK_SUMMARY '+json.dumps(plan['summary']),
        'static const struct { uint8_t kind,a,b,c,d; } link_cases[] = {']
    lines += ['{'+','.join(map(str,[c['kind'],*c['params']]))+'},' for c in plan['cases']]
    lines += ['};','static const struct { uint32_t lo,hi; } link_expect[] = {']
    lines += [f'{{{hex(v["lo"])}U,{hex(v["hi"])}U}},' for c in plan['cases'] for v in c['expected']]
    lines += ['};','#endif','']
    with Path(destination).open('a',encoding='utf8') as stream:stream.write('\n'.join(lines))
