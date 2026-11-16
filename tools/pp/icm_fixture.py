"""Reviewed descriptor bindings and independent SHA known answers for ICM."""
import hashlib
import json
from pathlib import Path

from .board_modes import load as load_modes
from .identity_fixture import dsu_identity_plan


def padded_message(message):
    """FIPS 180-4 padding, explicitly supplied to the compression hardware."""
    return message + b'\x80' + bytes((55-len(message)) % 64) + (len(message)*8).to_bytes(8, 'big')


def hash_vectors():
    # The first two have published FIPS answers. Others cross padding/block
    # boundaries with non-repeating bytes; hashlib is independent of Renode.
    messages = [b'', b'abc'] + [bytes((i*37+11) % 256 for i in range(n)) for n in (55,56,63,64,119,120,256)]
    return [dict(length=len(m), padded=padded_message(m).hex(),
                 digests={a:hashlib.new(a,m).hexdigest() for a in ('sha1','sha224','sha256')}) for m in messages]


def icm_hash_plan(board, revision, root):
    root=Path(root);review=load_modes(board,revision,root)
    if not review or not review['applicable']:raise ValueError('ICM fixture needs an exact-revision review')
    b=review['plans'].get('ICM',{}).get('peripheral_binding',{})
    irq=b.get('irq') or {}
    if (b.get('ip'),b.get('ip_version'))!=('icm_u2010','1.2.0') or b.get('bus')!='HPB2' or irq.get('shared'):
        raise ValueError('Adapt ICM fixture to the reviewed IP/bus/IRQ')
    if (any(type(b.get(k)) is not int or b[k]!=-1 for k in ('gclk_core','gclk_slow')) or
            b.get('dma_triggers')!=[] or b.get('events')!={'generators':[],'users':[]}):
        raise ValueError('Adapt ICM fixture for clock/DMA routes')
    d=json.loads((root/'devices'/(review['spec']['device']+'.json')).read_text())
    instances={i['name']:i for i in d['instances']};m=instances.get('MCLK',{})
    if m.get('ip')!='mclk_u2234':raise ValueError('Adapt ICM fixture clock controller')
    regs={r['name']:r for r in d['ips'][m['ip']]['views'][0]['registers']}
    gates={}
    for name in ('AHBMASK','APBCMASK'):
        fields=[f for f in regs.get(name,{}).get('fields',[]) if f['name'].rstrip('_')=='ICM']
        if len(fields)!=1 or fields[0]['width']!=1:raise ValueError('ICM fixture needs exact AHB/APBC gates')
        gates[name]=fields[0]['mask']
    regs={r['name']:r for r in d['ips'][b['ip']]['views'][0]['registers']}
    expected={'CFG':0,'CTRL':4,'SR':8,'IER':16,'IDR':20,'IMR':24,'ISR':28,'UASR':32,'DSCR':48,'HASH':52,'UIHVAL':56}
    if set(regs)!=set(expected) or any(regs[n]['offset']!=o or regs[n]['size']!=4 for n,o in expected.items()):
        raise ValueError('Adapt ICM fixture register layout')
    if regs['DSCR']['wmask']!=0xFFFFFFC0 or regs['HASH']['wmask']!=0xFFFFFF80:
        raise ValueError('ICM fixture needs reviewed descriptor/digest alignment')
    if type(b.get('base')) is not int or type(b.get('pac_id')) is not int or type(irq.get('line')) is not int:
        raise ValueError('ICM fixture needs concrete address/PAC/IRQ bindings')
    identity=dsu_identity_plan(board,revision,root)
    return dict(schema='pp-icm-hash-plan/1',board=board,device=review['spec']['device'],revision=revision,
        identity=identity,binding=b,gates=gates,vectors=hash_vectors(),
        expected_line=f"icm-plan: base=0x{b['base']:08X} pac={b['pac_id']} irq={irq['line']} vectors=9",
        scope='Software-padded SHA1/224/256 known answers, RAM/flash sources, bounded four-region/gather lists and owned output guards. No timing, continuous monitoring, custom IV, bus-fault, sleep or complete ICM qualification.')


def write_icm_hash_header(plan,destination):
    b=plan['binding'];irq=b['irq'];vectors=plan['vectors']
    def array(data):return '{'+','.join(f'0x{x:02X}' for x in data)+'}'
    lines=['/* Generated independently padded vectors and hashlib known answers. */','#ifndef PP_ICM_PLAN_H','#define PP_ICM_PLAN_H','#define PP_ICM_PLAN_PRESENT 1',
           f'_Static_assert(ICM_BASE_ADDRESS == {hex(b["base"])}U, "ICM SDK address changed");',
           f'_Static_assert(ICM_INSTANCE_ID == {b["pac_id"]} && {irq["name"]}_IRQn == {irq["line"]}, "ICM SDK identity changed");',
           f'_Static_assert(MCLK_AHBMASK_ICM_Msk == {hex(plan["gates"]["AHBMASK"])}U && MCLK_APBCMASK_ICM_Msk == {hex(plan["gates"]["APBCMASK"])}U, "ICM SDK gates changed");',
           '#define PP_ICM_PLAN_LINE '+json.dumps(plan['expected_line']),f'#define PP_ICM_VECTOR_COUNT {len(vectors)}U',
           'static const struct { unsigned int bytes; unsigned char data[320]; unsigned char digest[3][32]; } pp_icm_vectors[] __attribute__((aligned(4))) = {']
    for v in vectors:
        data=bytes.fromhex(v['padded']);digests=[bytes.fromhex(v['digests'][a]) for a in ('sha1','sha224','sha256')]
        lines.append('  {'+str(len(data))+','+array(data)+',{'+','.join(array(x) for x in digests)+'}},')
    lines+=['};','#endif','']
    Path(destination).write_text('\n'.join(lines),encoding='utf8')
