"""Exact-board internal SERCOM transmit characterization into CCL.

PAD0-positive frame cells have a source-derived oracle. The v2 contract
adds measured wrong-pad-low controls before, during and after each frame.
"""
import hashlib,json
from pathlib import Path
from .ccl_fixture import ccl_logic_plan
from .board_modes import load as load_modes


def frame(case):
    data=[(case['value']>>k)&1 for k in range(case['bits'])]
    if not case['order']:data.reverse()
    if case['mode']==3:return data
    parity=[] if not case['parity'] else [(sum(data)&1)^(case['parity']==2)]
    return [0,*data,*parity,*([1]*(1+case['stop']))]


def expectation(case,wrong_pad_controls):
    cells=frame(case);width=(1<<len(cells))-1
    if case['pad0'] or not wrong_pad_controls:
        return sum((v^case['invert'])<<k for k,v in enumerate(cells)),width if case['pad0'] else 0
    mask=width|(3<<16)
    return mask if case['invert'] else 0,mask


def ccl_serial_plan(board,revision,root):
    root=Path(root);base=ccl_logic_plan(board,revision,root);review=load_modes(board,revision,root)
    if (board,revision)!=('ev29g58a',2):raise ValueError('SERCOM CCL needs exact C0 source review')
    names=['CCL','PORT','GCLK','MCLK']+[f'SERCOM{n}' for n in range(4)]
    bindings={n:review['plans'][n]['peripheral_binding'] for n in names}
    for n in range(4):
        b=bindings[f'SERCOM{n}']
        if (b['ip'],b['ip_version'])!=('sercom_u2201','3.1.1') or b['gclk_core']<0:raise ValueError('SERCOM source/clock changed')
    if not all(any(s['pad']==pad and s['index']==index and s['pmux']==3 for s in bindings['SERCOM1']['pin_options']) for pad,index in [('PA00',0),('PA01',1)]):
        raise ValueError('VCOM must bind reviewed PA00/PAD0 and PA01/PAD1 function D')
    device=json.loads((root/'devices'/f'{base["device"]}.json').read_text())
    inst=next(i for i in device['instances'] if i['name']=='MCLK')
    regs={r['name']:r for v in device['ips'][inst['ip']]['views'] for r in v['registers']}
    masks={n:0 for n in ['APBAMASK','APBBMASK','APBCMASK','APBDMASK']};gates={};pac=[0]*4
    for name,b in bindings.items():
        pac[b['pac_id']//32]|=1<<(b['pac_id']%32)
        if name in ['GCLK','MCLK']:continue
        reg={'HPB0':'APBAMASK','HPB1':'APBBMASK','HPB2':'APBCMASK','HPB3':'APBDMASK'}[b['bus']]
        f=next(f for f in regs[reg]['fields'] if f['name'].rstrip('_')==name)
        gates[name]=dict(register=reg,mask=f['mask']);masks[reg]|=f['mask']
    cases=[]
    def add(n,x,invert,mode,value,order=1,bits=8,parity=0,stop=0,pinout=0,spi_mode=0):
        c=dict(lut=n,input=x,invert=invert,mode=mode,value=value,order=order,bits=bits,parity=parity,stop=stop,pinout=pinout,spi_mode=spi_mode)
        chsize={5:5,6:6,7:7,8:0,9:1}[bits]
        c['ctrla']=(mode<<2)|(pinout<<16)|(order<<30)|2
        if mode==1:
            c['ctrla']|=(1<<13)|((1 if parity else 0)<<24)
            c['ctrlb']=(1<<16)|chsize|(stop<<6)|((parity==2)<<13)
            c['period_cycles']=1536;c['first_cycles']=768;c['baud']=96
            c['pad0']=pinout in (0,2,3)
        else:
            c['ctrla']|=((spi_mode&1)<<28)|((spi_mode>>1)<<29)
            c['ctrlb']=0;c['period_cycles']=512;c['first_cycles']=384;c['baud']=255
            c['pad0']=pinout in (0,3)
        cells=frame(c);c['cells']=len(cells)
        c['expected_bits'],c['mask']=expectation(c,True)
        c['id']=len(cases);cases.append(c)
    for n in range(4):
        for x in range(3):
            for invert in range(2):
                for value in (0,0x33,0x55,0x7F):add(n,x,invert,1,value)
                add(n,x,invert,1,0x53,order=0)
                for bits in (5,6,7,9):add(n,x,invert,1,0x155 if bits==9 else 0x55,bits=bits)
                for parity in (1,2):add(n,x,invert,1,0x55,parity=parity)
                add(n,x,invert,1,0x55,stop=1)
                for pinout in (1,2,3):add(n,x,invert,1,0x55,pinout=pinout)
                for spi_mode in range(4):
                    for order in range(2):
                        for pinout in range(4):
                            for value in (0x35,0xA6):add(n,x,invert,3,value,order=order,pinout=pinout,spi_mode=spi_mode)
    base.update(schema='pp-ccl-serial-plan/2',app='cclserial',bindings=bindings,bus_gates=gates,bus_masks=masks,pac_masks=pac,
        clock_channels=sorted({bindings[n]['gclk_core'] for n in gates if n!='PORT'}),cases=cases,observations=len(cases)*3,
        logical_uart_payload=''.join(chr(c['value']&((1<<c['bits'])-1)&255) for c in cases if c['lut']==1 and c['mode']==1),
        expected_line=f'ccl-serial: LUTs=4 inputs=3 sources=SERCOM0..3 cases={len(cases)} values={len(cases)*3}; physical SERCOM pads unmuxed',
        summary=f'cclserial: {len(cases)} USART/SPI frames and wrong-pad controls checked; settled routes only',
        source='DS60001632H 36.6.2.4 SERCOM PAD0 input; chapters30/31 transmit pinout and frame formats; DFP1.3.221 U2201 v3.1.1.',
        scope='Internal transmit routing: every LUT/input selector and both polarities; PAD0-positive frame cells and wrong-pad-low before/frame/after controls. Positive idle/post levels are retained without comparison. No exact phase, external pad, CTS/RS485 handshake or full SERCOM/CCL/electrical claim.')
    base['contract_sha256']=hashlib.sha256(json.dumps(cases,separators=(',',':')).encode()).hexdigest()
    validate(base);return base


def validate(p):
    if p['schema'] not in ('pp-ccl-serial-plan/1','pp-ccl-serial-plan/2') or (p['board'],p['device'],p['revision'])!=('ev29g58a','pic32cm5164jh01048',2):raise ValueError('Unreviewed serial CCL identity')
    if len(p['cases'])!=1896 or p['observations']!=5688 or len({c['id'] for c in p['cases']})!=1896:raise ValueError('Serial CCL geometry changed')
    for k,c in enumerate(p['cases']):
        if c['bits'] not in (5,6,7,8,9) or c['order'] not in (0,1) or c['parity'] not in (0,1,2) or c['stop'] not in (0,1) or c['pinout'] not in range(4) or c['spi_mode'] not in range(4) or not 0<=c['value']<=511:raise ValueError('Invalid serial format')
        cells=frame(c)
        if c['id']!=k or c['lut'] not in range(4) or c['input'] not in range(3) or c['invert'] not in (0,1) or c['mode'] not in (1,3):raise ValueError('Invalid serial CCL case')
        if c['cells']!=len(cells) or (c['expected_bits'],c['mask'])!=expectation(c,p['schema'].endswith('/2')):raise ValueError('Serial CCL oracle changed')
        a=(c['mode']<<2)|(c['pinout']<<16)|(c['order']<<30)|2
        if c['mode']==1:
            a|=(1<<13)|((1 if c['parity'] else 0)<<24)
            b=(1<<16)|{5:5,6:6,7:7,8:0,9:1}[c['bits']]|(c['stop']<<6)|((c['parity']==2)<<13)
            policy=(1536,768,96,c['pinout'] in (0,2,3))
        else:
            a|=((c['spi_mode']&1)<<28)|((c['spi_mode']>>1)<<29);b=0;policy=(512,384,255,c['pinout'] in (0,3))
            if (c['bits'],c['parity'],c['stop'])!=(8,0,0):raise ValueError('Unreviewed SPI format')
        if (c['ctrla'],c['ctrlb'])!=(a,b) or (c['period_cycles'],c['first_cycles'],c['baud'],c['pad0'])!=policy:raise ValueError('Serial register/timing/pinout policy changed')
    if p['outputs']!=[dict(lut=n,pad=f'PA{pin:02}',group=0,pin=pin,pmux=8) for n,pin in enumerate([7,11,25])]:raise ValueError('Serial CCL observer changed')
    if hashlib.sha256(json.dumps(p['cases'],separators=(',',':')).encode()).hexdigest()!=p['contract_sha256']:raise ValueError('Serial CCL contract changed')


def write_header(p,destination):
    validate(p)
    lines=['/* Generated exact C0 SERCOM -> CCL frame fixture. */','#ifndef PP_CCL_SERIAL_PLAN_H','#define PP_CCL_SERIAL_PLAN_H',
      '#define PP_CCL_SERIAL_LINE '+json.dumps(p['expected_line']),'#define PP_CCL_SERIAL_SUMMARY '+json.dumps(p['summary'])]
    for name,b in p['bindings'].items():
        lines+=[f'_Static_assert({name}_BASE_ADDRESS=={hex(b["base"])}U && {name}_INSTANCE_ID=={b["pac_id"]},"{name} binding changed");']
        if b['gclk_core']>=0:lines+=[f'_Static_assert({name}_GCLK_ID'+('_CORE' if name.startswith('SERCOM') else '')+f'=={b["gclk_core"]},"{name} clock changed");']
    lines+=['static const uint8_t ss_channels[]={'+','.join(str(v) for v in p['clock_channels'])+'};',
      'static const uint32_t ss_buses[4]={'+','.join(hex(v)+'U' for v in p['bus_masks'].values())+'};',
      'static const uint32_t ss_pac[4]={'+','.join(hex(v)+'U' for v in p['pac_masks'])+'};',
      'static const struct { uint8_t group,pin,pmux; } ss_outputs[3]={'+','.join('{'+','.join(str(o[k]) for k in ['group','pin','pmux'])+'}' for o in p['outputs'])+'};',
      'static sercom_registers_t *const ss_sources[4]={SERCOM0_REGS,SERCOM1_REGS,SERCOM2_REGS,SERCOM3_REGS};',
      'static const struct { uint8_t source,group,pin,pmux; } ss_source_pads[]={']
    for n in range(4):
        for s in p['bindings'][f'SERCOM{n}']['pin_options']:
            if s['pad'][0:2] not in ['PA','PB']:raise ValueError('Unreviewed serial pad bank')
            lines+=['{'+f'{n},{ord(s["pad"][1])-65},{int(s["pad"][2:])},{s["pmux"]}'+'},']
    lines+=['};','static const struct { uint32_t ctrla,ctrlb,expected,mask; uint16_t value,period,first,baud; uint8_t n,x,invert,mode,cells; } ss_cases[]={']
    for c in p['cases']:
        lines+=['{'+','.join(str(c[k])+'U' for k in ['ctrla','ctrlb','expected_bits','mask','value','period_cycles','first_cycles','baud','lut','input','invert','mode','cells'])+'},']
    lines+=['};','#endif',''];Path(destination).write_text('\n'.join(lines),encoding='utf8')
