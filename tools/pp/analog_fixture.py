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
        '#define PP_ANALOG_LOGIC_APP '+json.dumps(plan.get('app','aclogic')),
        '#define PP_ANALOG_LOGIC_LINE '+json.dumps(plan['expected_line']),
        'static const struct { unsigned char group,pin,pmux; } pp_logic_outputs[3] = {']
    lines += [f'    {{{p["group"]},{p["pin"]},{p["pmux"]}}}, /* {p["pad"]}: LUT{p["lut"]} */' for p in plan['outputs']]
    lines += ['};','static const unsigned char pp_logic_observer[4] = {'+','.join(map(str,plan['lut_observers']))+'};','#endif','']
    Path(destination).write_text('\n'.join(lines),encoding='utf8')


def ccl_ac_plan(board,revision,root):
    plan=analog_logic_plan(board,revision,root);cases=[]
    phases=['dac-midpoint','initial','source-off','changed-while-off','source-on-changed','source-restored','lut-off','lut-on',
            'ccl-off','ccl-on','out-off','out-restored','ac-off','ac-on','ccl-reset']
    def expected(pattern,ready,result,enabled,out,ac=1,ccl=1,lut=1):
        # DS60001632H p.963: STATE is valid only while its READY bit is one.
        mask=0xFFFFFFF0|ready
        value=(pattern&ready)|(ready<<4)|(result<<8)|(enabled<<9)|(out<<10)|(ac<<12)|(ccl<<13)|(lut<<14)|(1<<15)|(0x42<<16)
        return dict(value=value,mask=mask)
    def add(kind,n,x,invert,out,code,values,initial=0):
        start=sum(len(c['expected']) for c in cases)
        cases.append(dict(id=f'{"patterns" if kind==0 else "controls"}-d{code}-n{n}-x{x}-i{invert}-o{out}-s{initial}',kind=kind,
            lut=n,input=x,invert=invert,out=out,code=code,initial=initial,expected=values,observation_start=start,observation_end=start+len(values)))
    for code in [320,704]:
        for out in range(3):
            for n in range(4):
                for x in range(3):
                    for invert in range(2):
                        guard=expected(15 if code==320 else 0,15,(int(code==320 and out!=0))^invert,1,out)
                        add(0,n,x,invert,out,code,[guard,*[expected(p,15,(((p>>n)&1) if out else 0)^invert,1,out) for p in range(16)]])
        for out in [1,2]:
            for n in range(4):
                high=(1<<n) if code==320 else 15;low=high&~(1<<n)
                for x in range(3):
                    for invert in range(2):
                        def e(pattern,ready,result,enabled=1,source_out=out,ac=1,ccl=1,lut=1):
                            return expected(pattern,ready,result,enabled,source_out,ac,ccl,lut)
                        for initial in [0,1]:
                            start=high if initial else low;changed=low if initial else high
                            held=initial if out==2 else 0
                            add(1,n,x,invert,out,code,[
                                e(15 if code==320 else 0,15,int(code==320)^invert),
                                e(start,15,initial^invert),e(start,15&~(1<<n),held^invert,0),e(changed,15&~(1<<n),held^invert,0),
                                e(changed,15,(1-initial)^invert),e(start,15,initial^invert),e(start,15,0,lut=0),e(start,15,initial^invert),
                                e(start,15,0,ccl=0),e(start,15,initial^invert),e(start,15,invert,source_out=0),e(start,15,initial^invert),
                                e(start,0,held^invert,ac=0),e(start,15,initial^invert),e(start,15,0,ccl=0,lut=0)],initial)
    plan.update(schema='pp-ccl-ac-plan/1',app='cclac',cases=cases,observations=sum(len(c['expected']) for c in cases),control_phases=phases,
        dac_codes=[320,704],scaler_low=11,scaler_high=51,dac_midpoint_scaler=31,settle_us=50,sync_holds_last_level_on_disable=True,
        capture_order='CCL pad before AC register reads; then STATE, READY, selected COMPCTRL, global enables and readable DAC CTRLB/READY. DATA is write-only; midpoint comparator guards independently distinguish the two codes.',
        fields=dict(state=[0,4],ready=[4,4],ccl_output=[8,1],source_enable=[9,1],source_out=[10,2],ac_enable=[12,1],ccl_enable=[13,1],lut_enable=[14,1],dac_ready=[15,1],dac_ctrlb=[16,8]),
        expected_line='ccl-ac: comparators=4 selectors=3 OUT=OFF,ASYNC,SYNC cases=336 values=5328 outputs=PA07,PA11,PA25; LUT3 via LINK2',
        summary='cclac: 336 routing/enable/OUT cases and 5328 raw observations checked',
        source='DS60001632H pp.890-891 AC[n%4] on all three selectors; pp.963,968-970 READY validity, enable protection and OUT1/2 for internal CCL; exact DFP1.3.221 and reviewed board loads.',
        scope='Internal independent DAC/scaler states on all four LUT/input selectors, OFF/ASYNC/SYNC with FLEN0, local/global source/consumer enable and recovery. No external analog accuracy, filter phase, pin remux or full AC/DAC/CCL/electrical qualification.')
    plan['contract_sha256']=hashlib.sha256(json.dumps(cases,separators=(',',':')).encode()).hexdigest()
    return plan


def validate_ccl_ac_plan(plan):
    if (plan.get('schema')!='pp-ccl-ac-plan/1' or plan.get('app')!='cclac' or
        (plan.get('board'),plan.get('device'),plan.get('revision'))!=('ev29g58a','pic32cm5164jh01048',2) or
        plan['outputs']!=[dict(lut=n,pad=f'PA{pin:02}',group=0,pin=pin,pmux=8) for n,pin in enumerate([7,11,25])] or
        plan['lut_observers']!=[0,1,2,2] or plan['dac_codes']!=[320,704] or
        (plan['scaler_low'],plan['scaler_high'],plan['dac_midpoint_scaler'],plan['settle_us'])!=(11,51,31,50) or plan['sync_holds_last_level_on_disable'] is not True):
        raise ValueError('Unreviewed CCL AC fixture identity/routes/stimuli')
    offset=0;counts=[0,0];params=set()
    for c in plan['cases']:
        k=c['kind'];n=c['lut'];x=c['input'];invert=c['invert'];out=c['out'];code=c['code'];initial=c['initial']
        if (any(type(v) is not int for v in [k,n,x,invert,out,code,initial]) or k not in [0,1] or not 0<=n<4 or not 0<=x<3 or
            invert not in [0,1] or out not in ([0,1,2] if k==0 else [1,2]) or code not in [320,704] or initial not in ([0] if k==0 else [0,1])):raise ValueError('Invalid CCL AC case')
        count=17 if k==0 else 15
        if len(c['expected'])!=count or c['observation_start']!=offset or c['observation_end']!=offset+count:raise ValueError('Invalid CCL AC observation span')
        for e in c['expected']:
            v=e['value'];mask=e['mask']
            if (type(v) is not int or type(mask) is not int or not 0<=v<=0xFFFFFFFF or
                mask!=(0xFFFFFFF0|((v>>4)&15)) or v&mask!=v):raise ValueError('CCL AC may mask only invalid STATE bits')
        counts[k]+=1;params.add((k,n,x,invert,out,code,initial));offset+=count
    if (counts!=[144,192] or len(params)!=336 or offset!=5328 or plan['observations']!=offset or
        hashlib.sha256(json.dumps(plan['cases'],separators=(',',':')).encode()).hexdigest()!=plan['contract_sha256']):raise ValueError('CCL AC contract changed')


def write_ccl_ac_header(plan,destination):
    validate_ccl_ac_plan(plan);write_analog_logic_header(plan,destination)
    lines=['#ifndef PP_CCL_AC_PLAN_H','#define PP_CCL_AC_PLAN_H',
        f'#define PP_CCL_AC_VALUES {plan["observations"]}U',f'#define PP_CCL_AC_LOW {plan["scaler_low"]}U',f'#define PP_CCL_AC_HIGH {plan["scaler_high"]}U',
        f'#define PP_CCL_AC_MIDPOINT {plan["dac_midpoint_scaler"]}U',
        f'#define PP_CCL_AC_SETTLE_US {plan["settle_us"]}U','#define PP_CCL_AC_SUMMARY '+json.dumps(plan['summary']),
        'static const struct { uint16_t code; uint8_t kind,n,x,invert,out,initial; } ccl_ac_cases[] = {']
    lines += ['{'+','.join(str(c[k]) for k in ['code','kind','lut','input','invert','out','initial'])+'},' for c in plan['cases']]
    lines += ['};','static const struct { uint32_t value,mask; } ccl_ac_expect[] = {']
    lines += [f'{{{hex(e["value"])}U,{hex(e["mask"])}U}},' for c in plan['cases'] for e in c['expected']]
    lines += ['};','#endif','']
    with Path(destination).open('a',encoding='utf8') as stream:stream.write('\n'.join(lines))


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
