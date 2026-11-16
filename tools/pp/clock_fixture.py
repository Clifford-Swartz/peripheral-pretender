"""Derive reviewed internal FREQM routes and constraints for an exact device."""
import json
from pathlib import Path
import re

from .board_modes import load as load_modes
from .identity_fixture import dsu_identity_plan


def internal_freqm_plan(board,revision,root):
    root=Path(root);review=load_modes(board,revision,root)
    if not review or not review['applicable']:
        raise ValueError('Internal FREQM fixture needs an exact-revision source review')
    expected={'FREQM':('freqm_u2257','1.0.1'),'GCLK':('gclk_u2122','1.1.2'),
              'OSCCTRL':('oscctrl_u2119','2.2.0'),'MCLK':('mclk_u2234','2.0.0')}
    bindings={}
    for name,identity in expected.items():
        binding=review['plans'].get(name,{}).get('peripheral_binding',{})
        if (binding.get('ip'),binding.get('ip_version'))!=identity:
            raise ValueError('Internal FREQM fixture needs reviewed compatible clock IP versions')
        bindings[name]=binding
    policy=review['spec'].get('fixture_routes',{}).get('internal_freqm',{})
    if (policy.get('preserve_generator0') is not True or policy.get('preserve_vcom') is not True or
            policy.get('output_pins_enabled') is not False or policy.get('external_xosc_test') is not False):
        raise ValueError('Internal FREQM policy must preserve core/VCOM and forbid output pins/external-XOSC tests')
    if (policy.get('msr_channel_off_behavior')!='zero_done_observed' or policy.get('stopped_signal_erratum_unresolved') is not True or
            not {'2.6.1','2.6.2','2.6.3','2.8.1','2.8.2'}<=set(policy.get('errata',[]))):
        raise ValueError('Internal FREQM fixture needs exact reviewed C0 FREQM/PLL errata behavior')
    g=bindings['GCLK'];count=int(g['params']['GEN_NUM']);channels=int(g['params']['NUM'])
    slots={k:policy.get(k) for k in ['reference_generator','measurement_generator','pll_reference_generator','pll_measurement_generator']}
    if any(type(n) is not int or not 0<n<count for n in slots.values()):
        raise ValueError('Internal FREQM fixture requires supported non-core generator slots')
    ref,msr,pllref,pllmsr=[slots[k] for k in slots]
    if len({ref,msr,pllref})!=3 or pllmsr!=msr:
        raise ValueError('Internal FREQM fixture needs distinct reference/measurement/PLL-reference and reused measurement output')
    bits=policy.get('divider_bits',[]);limits=policy.get('generator_max_hz',[])
    if (len(bits)!=count or len(limits)!=count or any(type(n) is not int or n<=0 for n in bits+limits)
            or bits[ref]!=16 or bits[msr]!=8 or bits[pllref]<6):
        raise ValueError('Internal FREQM probe requires reviewed16-bit reference/8-bit measurement divider widths')
    if (policy.get('oscillator_hz')!=48000000 or policy.get('pll_reference_hz')!=1000000 or
            policy.get('pll_target_hz')!=72000000 or policy.get('oscillator_max_hz')!=49500000 or
            policy.get('pll_max_from_rc_hz')!=74250000 or limits[msr]<74250000 or limits[pllref]<1031250):
        raise ValueError('Internal FREQM probe needs reviewed48MHz/1MHz/72MHz clocks with RC headroom')
    clocks=dict(measurement=int(bindings['FREQM']['params']['GCLK_ID_MSR']),
                reference=int(bindings['FREQM']['params']['GCLK_ID_REF']),pll_reference=int(bindings['OSCCTRL']['params']['GCLK_ID_FDPLL']))
    catalog=json.loads((root/'tools/pp_web/boards'/board/'board.json').read_text(encoding='utf8'))
    d=json.loads((root/'devices'/(catalog['device']+'.json')).read_text(encoding='utf8'))
    vcom=re.match(r'(SERCOM\d+)\b',catalog.get('vcom',''))
    unit=next((i for i in d['instances'] if vcom and i['name']==vcom[1]),{})
    clocks['vcom']=unit.get('gclk_core',-1)
    if any(type(n) is not int or not 0<=n<channels for n in clocks.values()) or len(set(clocks.values()))!=4:
        raise ValueError('Internal FREQM fixture needs distinct exact FREQM/PLL/VCOM channel bindings')
    if bindings['FREQM']['irq']!={'line':4,'name':'FREQM','input':0,'shared':False}:
        raise ValueError('Internal FREQM probe needs an adapted dedicated IRQ binding')
    mclk=next(i for i in d['instances'] if i['name']=='MCLK')
    regs=d['ips'][mclk['ip']]['views'][0]['registers']
    apba=next(r for r in regs if r['name']=='APBAMASK')
    mask=next((f['mask'] for f in apba['fields'] if f['name'].rstrip('_')=='FREQM'),None)
    if type(mask) is not int or mask<=0:raise ValueError('Missing exact FREQM APBA clock gate')
    reg=next(r for r in d['ips'][g['ip']]['views'][0]['registers'] if r['name']=='GENCTRL')
    field=next(f for f in reg['fields'] if f['name']=='SRC')
    sources={name:[v['value'] for v in field['values'] if v['name']==name] for name in ['OSC48M','FDPLL96M']}
    if any(len(v)!=1 for v in sources.values()):raise ValueError('Internal FREQM fixture needs named OSC48M/FDPLL96M sources')
    identity=dsu_identity_plan(board,revision,root)
    line=f"clock-fixture: refgen={ref} msrgen={msr} pllrefgen={pllref} refclk={clocks['reference']} msrclk={clocks['measurement']} pllclk={clocks['pll_reference']}"
    return dict(schema='pp-internal-freqm-plan/1',board=board,device=catalog['device'],revision=revision,identity=identity,
                generators=slots,clocks=clocks,sources={k:v[0] for k,v in sources.items()},freqm_apba_mask=mask,
                divider_bits=bits,generator_max_hz=limits,policy=policy,expected_line=line,
                mode_plan=identity['mode_plan'],scope='Internal OSC48M ratios and legal spare-generator FDPLL96M output. Preserve core/VCOM/SWD; no clock IO/XOSC, absolute accuracy/PVT, full clock/power or FREQM qualification.')


def write_internal_freqm_header(plan,destination):
    slots=plan['generators'];clocks=plan['clocks']
    constants=dict(PP_FREQM_PLAN_PRESENT=1,REF_GEN=slots['reference_generator'],MSR_GEN=slots['measurement_generator'],
        PLL_REF_GEN=slots['pll_reference_generator'],PLL_MSR_GEN=slots['pll_measurement_generator'],
        S_OSC48M=plan['sources']['OSC48M'],S_DPLL=plan['sources']['FDPLL96M'],PP_FM_MSR_STALL=0,PP_FM_VCOM_CORE=clocks['vcom'],
        PP_FM_PLL_LDR=71,PP_FM_PLL_COUNT=391680)
    lines=['/* Generated reviewed internal-clock fixture; do not hand-edit. */','#ifndef PP_FREQM_PLAN_H','#define PP_FREQM_PLAN_H']
    lines+=['#define '+k+' '+str(v)+'U' for k,v in constants.items()]
    for name,value in [('FREQM_GCLK_ID_MSR',clocks['measurement']),('FREQM_GCLK_ID_REF',clocks['reference']),('OSCCTRL_GCLK_ID_FDPLL',clocks['pll_reference']),('MCLK_APBAMASK_FREQM_Msk',plan['freqm_apba_mask']),('CPU_CLOCK_HZ',48000000)]:
        lines+=['_Static_assert('+name+' == '+str(value)+'U, "Internal FREQM SDK/clock binding changed");']
    lines+=['_Static_assert(GCLK_GENCTRL_SRC_OSC48M == GCLK_GENCTRL_SRC(S_OSC48M), "OSC48M source encoding changed");',
            '_Static_assert(GCLK_GENCTRL_SRC_FDPLL96M == GCLK_GENCTRL_SRC(S_DPLL), "FDPLL source encoding changed");',
            '#define PP_FM_PLL_NAME "72m"','#define PP_FREQM_PLAN_LINE '+json.dumps(plan['expected_line']),'#endif','']
    Path(destination).write_text('\n'.join(lines),encoding='utf8')
