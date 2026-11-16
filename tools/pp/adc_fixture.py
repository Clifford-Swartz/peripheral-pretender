"""Generate reviewed U2247 ADC sequence bindings from an exact board/device."""
import json
from pathlib import Path
import re

from .board_modes import load as load_modes
from .gpio_fixture import eic_pull_plan


def adc_sequence_plan(board, revision, root, header, *, prepared_text=None):
    root=Path(root)
    review=load_modes(board,revision,root)
    if not review or not review['applicable']:
        raise ValueError('ADC sequence fixture needs an exact-revision mode review')
    required={'ADC0':('adc_u2247','2.4.0'),'ADC1':('adc_u2247','2.4.0'),
              'EIC':('eic_u2254','3.1.0'),'EVSYS':('evsys_u2256','1.0.2')}
    bindings={}
    for name,identity in required.items():
        binding=review['plans'].get(name,{}).get('peripheral_binding',{})
        if (binding.get('ip'),binding.get('ip_version'))!=identity:
            raise ValueError('ADC sequence fixture needs reviewed compatible ADC0/ADC1/EIC/EVSYS IP versions')
        bindings[name]=binding
    if any(bindings[name]['params'].get('MASTER_SLAVE_MODE')!=role for name,role in [('ADC0','1'),('ADC1','2')]):
        raise ValueError('ADC sequence fixture requires the reviewed ADC0 host / ADC1 client roles')
    route=eic_pull_plan(board,header,root,prepared_text=prepared_text)
    if route is None:
        raise ValueError('ADC sequence fixture needs reviewed unloaded EIC wiring facts')
    text=Path(header).read_text(encoding='utf8') if prepared_text is None else prepared_text
    if not re.search(r'^#define\s+CPU_CLOCK_HZ\s+48000000[Uu]?\s*$',text,re.M):
        raise ValueError('ADC sequence timing probe requires a reviewed 48 MHz CPU clock')
    catalog=json.loads((root/'tools/pp_web/boards'/board/'board.json').read_text(encoding='utf8'))
    descriptor=json.loads((root/'devices'/(catalog['device']+'.json')).read_text(encoding='utf8'))
    dmac=next((i for i in descriptor['instances'] if i['name']=='DMAC'),{})
    if (dmac.get('ip'),dmac.get('ip_version'))!=('dmac_u2223','2.4.0'):
        raise ValueError('ADC sequence fixture needs a reviewed compatible DMAC layout')

    def named_event(kind,instance,name):
        rows=[e for e in descriptor['events'][kind] if e['instance']==instance and e['name']==name]
        if len(rows)!=1 or type(rows[0]['index']) is not int:
            raise ValueError('ADC sequence fixture requires the exact named event '+name)
        return rows[0]['index']

    def trigger(name):
        rows=[t for t in descriptor['dmac_triggers'] if t['instance']==name and t['param']=='DMAC_ID_RESRDY']
        if len(rows)!=1 or str(rows[0]['id'])!=bindings[name]['params'].get('DMAC_ID_RESRDY'):
            raise ValueError('ADC sequence fixture needs a consistent exact ADC DMA trigger')
        return rows[0]['id']

    core=descriptor['core'];signature=core.get('dsu_did_signature');mask=core.get('dsu_did_mask')
    if (type(signature) is not int or type(mask) is not int or not 0<=signature<=0xFFFFFFFF or
            not 0<=mask<=0xFFFFFFFF or mask & 0xF00):
        raise ValueError('ADC sequence fixture needs reviewed DSU identity and revision bits 11:8')
    events=dict(eic_input=named_event('generators','EIC','EIC_EXTINT_'+str(route['extint'])),
                adc0_resrdy=named_event('generators','ADC0','ADC0_RESRDY'),
                adc0_start=named_event('users','ADC0','ADC0_START'),
                adc0_sync=named_event('users','ADC0','ADC0_SYNC'))
    clocks={name:bindings[name]['gclk_core'] for name in ['ADC0','ADC1','EIC']}
    try:clocks['EVSYS1']=int(bindings['EVSYS']['params']['GCLK_ID_1'])
    except (KeyError,ValueError):raise ValueError('ADC sequence fixture needs EVSYS channel 1 clock')
    if any(type(c) is not int or c<0 for c in clocks.values()):
        raise ValueError('ADC sequence fixture needs explicit generic clock bindings')
    triggers={name:trigger(name) for name in ['ADC0','ADC1']}
    line=(f"adcseq-fixture: {route['pad']} EXTINT{route['extint']} EIC{events['eic_input']} "
          f"RESRDY{events['adc0_resrdy']} START{events['adc0_start']} SYNC{events['adc0_sync']} DMA{triggers['ADC0']}")
    return dict(schema='pp-adc-sequence-plan/1',board=board,device=catalog['device'],revision=revision,
                did_expected=(signature & mask)|(revision<<8),did_mask=mask|0xF00,cpu_clock_hz=48000000,
                gpio=route,events=events,dma_triggers=triggers,clocks=clocks,
                mode_plan=review['plans']['ADC0']['mode_plan_ref'],
                descriptor_sha256=route['descriptor_sha256'],header_sha256=route['header_sha256'],
                expected_line=line,
                scope='Bounded internal ADC0 timing/scan/event/result-DMA and ADC0/1 dual flags. No external analog accuracy, PVT, full ADC1, all IRQ/DMA or complete mode qualification.')


def write_adc_sequence_header(plan,destination):
    route=plan['gpio'];events=plan['events']
    constants=dict(PP_ADCSEQ_PLAN_PRESENT=1,PP_ADCSEQ_DID=plan['did_expected'],PP_ADCSEQ_DID_MASK=plan['did_mask'],
                   GA=route['group'],FUNC_A=route['pmux'],PIN_IN=route['pin'],EXTINT_IN=route['extint'],
                   GEN_EIC_INPUT=events['eic_input'],GEN_ADC0_RESRDY=events['adc0_resrdy'],
                   USER_ADC0_START=events['adc0_start'],USER_ADC0_SYNC=events['adc0_sync'],TRIG_ADC0=plan['dma_triggers']['ADC0'])
    lines=['/* Generated exact-board ADC sequence bindings; do not hand-edit. */','#ifndef PP_ADCSEQ_PLAN_H','#define PP_ADCSEQ_PLAN_H']
    lines += ['#define '+name+' '+hex(value)+'U' for name,value in constants.items()]
    for macro,clock in [('ADC0_GCLK_ID','ADC0'),('ADC1_GCLK_ID','ADC1'),('EIC_GCLK_ID','EIC'),('EVSYS_GCLK_ID_1','EVSYS1')]:
        lines+=['_Static_assert('+macro+' == '+str(plan['clocks'][clock])+'U, "ADC sequence SDK clock binding changed");']
    lines+=['_Static_assert(CPU_CLOCK_HZ == 48000000U, "ADC sequence requires 48 MHz");',
            '#define PP_ADCSEQ_ROUTE_LINE '+json.dumps(plan['expected_line']),'#endif','']
    Path(destination).write_text('\n'.join(lines),encoding='utf8')
