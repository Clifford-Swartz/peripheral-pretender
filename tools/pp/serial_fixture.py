"""Derive bounded serial probe routes from reviewed board data, not guesses."""
import json
from pathlib import Path
import re

from .board_facts import load as load_facts
from .board_modes import load as load_modes


def spi_loopback_plan(board, revision, root):
    root=Path(root)
    review=load_modes(board,revision,root)
    facts=load_facts(board,root)
    if not review or not review['applicable'] or not facts:
        raise ValueError('SPI fixture needs exact-revision mode review and board wiring facts')
    free=set(facts['unloaded_edge_gpio_candidates'])
    catalog=json.loads((root/'tools/pp_web/boards'/board/'board.json').read_text(encoding='utf8'))
    descriptor=json.loads((root/'devices'/(catalog['device']+'.json')).read_text(encoding='utf8'))
    core=descriptor['core'];signature=core.get('dsu_did_signature');identity_mask=core.get('dsu_did_mask')
    if (type(signature) is not int or type(identity_mask) is not int or not 0<=signature<=0xFFFFFFFF or
            not 0<=identity_mask<=0xFFFFFFFF or identity_mask & 0xF00):
        raise ValueError('SPI fixture needs a reviewed DSU identity with revision bits 11:8')
    did_mask=identity_mask | 0xF00
    did_expected=(signature & identity_mask) | (revision<<8)
    mclk=next((i for i in descriptor['instances'] if i['name']=='MCLK'),None)
    registers=descriptor['ips'][mclk['ip']]['views'][0]['registers'] if mclk else []
    apbc=next((r for r in registers if r['name']=='APBCMASK' and r['size']==4),{})
    bus_fields={f['name'].rstrip('_'):f['mask'] for f in apbc.get('fields',[])}
    policy=review['spec'].get('fixture_routes',{}).get('spi_pad_loopback',{})
    exception=policy.get('vcom_repurpose')
    rows=[]
    for name,plan in review['plans'].items():
        binding=plan['peripheral_binding']
        if binding['ip']!='sercom_u2201' or binding['ip_version']!='3.1.1': continue
        pins=binding['pin_options']
        # DOPO=0: data PAD0, SCK PAD1. Prefer an entirely unloaded pair.
        candidates=[(a,b) for a in pins for b in pins if a['index']==0 and b['index']==1
                    and a['pad'] in free and b['pad'] in free and a['pmux']==b['pmux']]
        if candidates:
            data,clock=min(candidates,key=lambda ab:(ab[0]['pad'],ab[1]['pad'],ab[0]['pmux']))
            vcom=False
        else:
            if not exception or exception.get('instance')!=name or not catalog.get('vcom','').startswith(name+' '):
                raise ValueError(f'{name}: no reviewed unloaded SPI route or explicit VCOM observation plan')
            vcom_facts=next((c for c in facts['connections'] if c['id']=='vcom'),None)
            pads={exception.get('tx_pad'),exception.get('rx_pad')}
            other_reserved={p for c in facts['connections'] if c['id']!='vcom' for p in c['pads']}
            if (not vcom_facts or pads!=set(vcom_facts['pads']) or pads & other_reserved or
                    exception.get('clock_muxed') is not False or exception.get('ram_log_restore_uart') is not True):
                raise ValueError('VCOM exception must preserve other reservations, unmap SCK and restore UART from RAM observations')
            choices=[(a,b) for a in pins for b in pins if a['pad']==exception['tx_pad'] and a['index']==0
                     and b['pad']==exception['rx_pad'] and b['index']==1 and a['pmux']==b['pmux']]
            if len(choices)!=1: raise ValueError('VCOM exception must bind exact PAD0 TX and PAD1 RX muxes')
            data,clock=choices[0];vcom=True
        match=re.fullmatch(r'SERCOM([0-9]+)',name)
        if not match or binding['gclk_core'] is None or not binding['irq'] or binding['irq'].get('shared'):
            raise ValueError('SPI probe needs an exact SERCOM clock and dedicated IRQ binding')
        if bus_fields.get(name)!=(2<<int(match[1])):
            raise ValueError('SPI probe needs a reviewed APBC clock layout; adapt the binding for this device')
        def pin(s):
            m=re.fullmatch(r'P([AB])([0-9]{2})',s['pad'])
            if not m: raise ValueError('Unsupported GPIO binding')
            return dict(group=ord(m[1])-ord('A'),pin=int(m[2]),pmux=s['pmux'],pad=s['pad'])
        rows.append(dict(instance=name,number=int(match[1]),base=binding['base'],gclk=binding['gclk_core'],
                         irq=binding['irq']['line'],data=pin(data),clock=pin(clock),clock_muxed=not vcom,
                         vcom_repurpose=vcom,dopo=0,dipo=0))
    if not rows: raise ValueError('No source-reviewed SERCOM instances for this fixture')
    return dict(schema='pp-spi-loopback-plan/1',board=board,device=review['spec']['device'],revision=revision,
                did_expected=did_expected,did_mask=did_mask,
                mode_plan=review['plans'][rows[0]['instance']]['mode_plan_ref'],routes=rows,
                scope='Same-pad SPI host data loopback. SCK is deliberately unmuxed for VCOM; no external peer, timing or electrical qualification.')


def write_spi_loopback_header(plan, destination):
    # All interpolated values came from validated numeric/device bindings.
    lines=['/* Generated from reviewed exact-board SPI routes; do not hand-edit. */',
           '#ifndef PP_SPI_PLAN_H','#define PP_SPI_PLAN_H',
           '#define PP_SPI_PLAN_REVISION '+str(plan['revision'])+'U',
           '#define PP_SPI_PLAN_DID '+hex(plan['did_expected'])+'U',
           '#define PP_SPI_PLAN_DID_MASK '+hex(plan['did_mask'])+'U',
           'static const struct spi_route routes[] = {']
    for r in plan['routes']:
        a,b=r['data'],r['clock']
        lines.append('    { '+', '.join([str(r['number'])+'U',hex(r['base'])+'U',str(r['gclk'])+'U',str(r['irq'])+'U',
                     str(a['group'])+'U',str(a['pin'])+'U',str(a['pmux'])+'U',str(b['group'])+'U',str(b['pin'])+'U',
                     str(b['pmux'])+'U',str(int(r['clock_muxed']))+'U',str(int(r['vcom_repurpose']))+'U'])+' },')
    lines+=['};','#endif','']
    Path(destination).write_text('\n'.join(lines),encoding='utf8')
