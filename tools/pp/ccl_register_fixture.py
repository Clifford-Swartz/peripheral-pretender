"""Exact reviewed C0 CCL register-access and reversible PAC contract."""
import hashlib,json
from pathlib import Path
from .board_modes import load as load_modes
from .identity_fixture import dsu_identity_plan

LUT_MASK=0xFF7FFFB2
REGS=[(0,1),(4,1),(5,1)]+[(8+4*n,4) for n in range(4)]


def register_plan(board,revision,root):
    root=Path(root);review=load_modes(board,revision,root)
    if not review or not review['applicable']:raise ValueError('CCL register contract needs an exact-revision source review')
    bindings={}
    for name,signature in {'CCL':('ccl_u2225','2.0.0'),'PAC':('pac_u2120','1.1.0'),
                           'GCLK':('gclk_u2122','1.1.2'),'MCLK':('mclk_u2234','2.0.0')}.items():
        b=review['plans'].get(name,{}).get('peripheral_binding',{})
        if (b.get('ip'),b.get('ip_version'))!=signature:raise ValueError('CCL register contract needs reviewed '+name)
        bindings[name]=b
    c=bindings['CCL'];modes={m['id'] for m in review['plans']['CCL']['modes']}
    if (c['base'],c['pac_id'],c['gclk_core'],c['params'].get('LUT_NUM'),c['params'].get('SEQ_NUM'))!=(0x42005800,86,40,'4','2') or not {'register-reset-protection','pac-access'}<=modes:
        raise ValueError('CCL register geometry or source acceptance changed')
    d=json.loads((root/'devices'/(review['spec']['device']+'.json')).read_text())
    regs=d['ips'][c['ip']]['views'][0]['registers']
    signatures={r['name']:(r['offset'],r['size'],r['count'],r['stride'],r['reset'],r['impl'],r['wmask'],r['ro'],r['rdz']) for r in regs}
    if signatures!={'CTRL':(0,1,1,1,0,0x43,0x43,0,1),'SEQCTRL':(4,1,2,1,0,15,15,0,0),'LUTCTRL':(8,4,4,4,0,LUT_MASK,LUT_MASK,0,0)}:
        raise ValueError('CCL register layout/masks need source review')
    mclk=bindings['MCLK'];mi=d['ips'][mclk['ip']]
    fields=[f for v in mi['views'] for r in v['registers'] if r['name']=='APBCMASK' for f in r['fields'] if f['name'].rstrip('_')=='CCL']
    if len(fields)!=1:raise ValueError('Missing reviewed CCL APBC gate')
    ops=[];scenarios=[];reads=[];bit=1<<(c['pac_id']%32)
    def w(off,value,width=4):ops.append(dict(kind=0,offset=off,width=width,value=value,mask=0))
    def r(off,value,width=4,mask=0xFFFFFFFF):
        ops.append(dict(kind=1,offset=off,width=width,value=value,mask=mask));reads.append(value)
    def reset():
        w(0,1,1)
        # Deliberate enable-protection violations from earlier cases share
        # this PAC flag. Start the next independent access case clean.
        ops.append(dict(kind=6,offset=0,width=0,value=0,mask=0))
    def all_regs(values):
        for (off,width),value in zip(REGS,values,strict=True):r(off,value,width)
    def start(label):scenarios.append(dict(id=label,operation_start=len(ops),observation_start=len(reads)))
    def finish(flag=None):
        if flag is not None:
            ops.append(dict(kind=5,offset=0,width=4,value=bit if flag else 0,mask=bit));reads.append(bit if flag else 0)
        scenarios[-1].update(operation_end=len(ops),observation_end=len(reads))
    # All global/local enable topologies must reset every native register.
    for global_on in range(2):
        for mask in range(16):
            start(f'reset-g{global_on}-l{mask:02x}');reset()
            w(4,1,1);w(5,3,1)
            for n in range(4):w(8+4*n,(0x11*(n+1)<<24)|(2 if mask>>n&1 else 0))
            w(0,0x40|(global_on<<1),1);reset();all_regs([0]*7);finish()
    # Walking bits, complements and native reset masks, without activating
    # reserved selector/filter encodings (global ENABLE remains zero).
    for n in range(4):
        start(f'lut{n}-word-masks')
        for walking_bit in range(32):
            for value in [1<<walking_bit,(0xFFFFFFFF^(1<<walking_bit))&~2]:
                reset();w(8+4*n,value);r(8+4*n,value&LUT_MASK)
        finish()
    # Aligned byte/halfword lanes, with independently seeded neighbours.
    for n in range(4):
        for width,lanes in [(1,range(4)),(2,range(0,4,2)),(4,[0])]:
            for lane in lanes:
                start(f'lut{n}-width{width}-lane{lane}');reset()
                values=[0,1,3]+[(0x11*(k+1)<<24) for k in range(4)]
                w(4,1,1);w(5,3,1)
                for k in range(4):w(8+4*k,values[3+k])
                bits=((1<<(8*width))-1)<<(8*lane)
                w(8+4*n+lane,(1<<(8*width))-1,width)
                values[3+n]=(values[3+n]&~bits)|(bits&LUT_MASK)
                all_regs(values);r(8+4*n+lane,((values[3+n]>>(8*lane))&((1<<(8*width))-1)),width);finish()
    # Local LUT rules, both global states, all sixteen other-LUT topologies,
    # simultaneous enable/configuration and simultaneous disable/configuration.
    for variant in range(2):
        for global_on in range(2):
            for mask in range(16):
                for n in range(4):
                    for new_enable in range(2):
                        start(f'local-v{variant}-g{global_on}-l{mask:02x}-n{n}-e{new_enable}');reset()
                        values=[global_on<<1,1,3]+[((0x11*(k+1) if variant==0 else 0x6C+0x11*k)<<24)|(2 if mask>>k&1 else 0) for k in range(4)]
                        w(4,1,1);w(5,3,1)
                        for k in range(4):w(8+4*k,values[3+k])
                        w(0,global_on<<1,1)
                        value=(0xA57555A0 if variant==0 else 0xC3400010)|(new_enable<<1);w(8+4*n,value)
                        values[3+n]=((values[3+n]&~2)|(new_enable<<1)) if mask>>n&1 else value
                        # Measured exact C0: ignored LUT configuration changes
                        # are quiet, unlike the even-LUT sequencer protection.
                        # Variant1 independently holds out different truth,
                        # selector, event and filter configurations.
                        all_regs(values);finish(False)
    # Sequencers depend only on their own even LUT, including cross-pair and
    # odd-only enable controls, in both global enable states.
    for global_on in range(2):
        for mask in range(16):
            start(f'seq-g{global_on}-l{mask:02x}');reset();w(4,1,1);w(5,2,1)
            for n in range(4):w(8+4*n,2 if mask>>n&1 else 0)
            w(0,global_on<<1,1);w(4,4,1);w(5,3,1)
            r(4,1 if mask&1 else 4,1);r(5,2 if mask&4 else 3,1);finish(bool(mask&5))
    for pair in range(2):
        start(f'seq{pair}-mask')
        for value in range(256):reset();w(4+pair,value,1);r(4+pair,value&15,1)
        finish()
    start('ctrl-lock-zero-reset')
    reset();w(0,0xFF,1);all_regs([0]*7) # SWRST dominates the write.
    w(0,0x40,1);r(0,0x40,1);w(0,0x42,1);r(0,0x42,1)
    w(0,2,1);r(0,0x42,1);w(0,0,1);r(0,0x40,1)
    w(0,0,1);r(0,0,1);w(0,0x42,1);r(0,0x42,1)
    w(0,0x41,1);all_regs([0]*7)
    for value in [0,0x40,2,0x42]:
        reset();w(0,value,1);w(0,value&~1,1);r(0,value,1)
    finish()
    # PAC: every native register, all LUT byte/halfword lanes, reads while
    # protected, error W1C and unprotected recovery. Only reversible SET/CLR.
    start('pac-access');reset()
    targets=[(0,1,0x40),(0,1,1),(4,1,2),(5,1,3)]
    targets += [(8+4*n+lane,width,(1<<(8*width))-1) for n in range(4) for width,lanes in [(1,range(4)),(2,range(0,4,2)),(4,[0])] for lane in lanes]
    for off,width,value in targets:
        reset();ops.append(dict(kind=2,offset=0,width=0,value=0,mask=0))
        ops.append(dict(kind=4,offset=0,width=4,value=bit,mask=bit));reads.append(bit)
        all_regs([0]*7)
        ops.append(dict(kind=5,offset=0,width=4,value=0,mask=bit));reads.append(0)
        w(off,value,width);all_regs([0]*7)
        ops.append(dict(kind=5,offset=0,width=4,value=bit,mask=bit));reads.append(bit)
        ops.append(dict(kind=6,offset=0,width=0,value=0,mask=0))
        ops.append(dict(kind=5,offset=0,width=4,value=0,mask=bit));reads.append(0)
        ops.append(dict(kind=3,offset=0,width=0,value=0,mask=0))
        ops.append(dict(kind=4,offset=0,width=4,value=0,mask=bit));reads.append(0)
        w(8,0x5A000000);r(8,0x5A000000);reset()
        ops.append(dict(kind=5,offset=0,width=4,value=0,mask=bit));reads.append(0)
    finish()
    reset();all_regs([0]*7)
    if len(reads)>8192 or len(ops)>16384:raise ValueError('CCL bounded contract budget exceeded')
    identity=dsu_identity_plan(board,revision,root)
    return dict(schema='pp-ccl-register-plan/1',board=board,device=review['spec']['device'],revision=revision,
        identity=identity,bindings=bindings,mode_plan=identity['mode_plan'],ccl_apbc_mask=fields[0]['mask'],
        pac_mask=bit,pac_irq=bindings['PAC']['irq']['line'],operations=ops,scenarios=scenarios,observations=len(reads),
        expected_values=reads,contract_sha256=hashlib.sha256(json.dumps(ops,separators=(',',':')).encode()).hexdigest(),
        expected_line=f'ccl-register: LUTs=4 pairs=2 PAC=86 GCLK=40 observations={len(reads)} operations={len(ops)}',
        summary=f'cclregs: {len(reads)} register observations, four LUTs/two sequencers and reversible PAC checked',
        source='DS60001632H pp.62,898-901 and exact DFP1.3.221: register notes/local enable protection. C0 capture shows quiet ignored LUT changes versus PAC errors on protected sequencers; retain the blanket PAC-prose conflict. Reserved encodings are access-only diagnostics.',
        scope='Native/register-lane masks, all-LUT enable topologies, both sequencer local locks, SWRST and reversible PAC/error/recovery; no pin remux, standby, clock phase, security or persistent locks.')


def control_plan(board,revision,root):
    """Independent CTRL masks and equal-value/lane protection boundaries."""
    plan=register_plan(board,revision,root)
    ops=[];reads=[];scenarios=[];pac_bit=plan['pac_mask']
    def w(off,value,width=4):ops.append(dict(kind=0,offset=off,width=width,value=value,mask=0))
    def r(off,value,width=4):
        ops.append(dict(kind=1,offset=off,width=width,value=value,mask=0xFFFFFFFF));reads.append(value)
    def clear():ops.append(dict(kind=6,offset=0,width=0,value=0,mask=0))
    def flag(value):
        ops.append(dict(kind=5,offset=0,width=4,value=pac_bit if value else 0,mask=pac_bit));reads.append(pac_bit if value else 0)
    def reset():w(0,1,1);clear()
    def start(name):scenarios.append(dict(id=name,operation_start=len(ops),observation_start=len(reads)))
    def finish():scenarios[-1].update(operation_end=len(ops),observation_end=len(reads))
    def all_regs(values):
        for (off,width),value in zip(REGS,values,strict=True):r(off,value,width)
    def seed(mask=0,variant=0):
        values=[0,1 if variant==0 else 2,3 if variant==0 else 4]+[((0x36 if variant==0 else 0x9C)+0x11*n)<<24|(2 if mask>>n&1 else 0) for n in range(4)]
        w(4,values[1],1);w(5,values[2],1)
        for n in range(4):w(8+4*n,values[3+n])
        return values
    # Every native CTRL byte pattern: reserved bits must not change data;
    # SWRST dominates all simultaneous values and resets populated neighbours.
    for value in range(256):
        start(f'ctrl-mask-{value:02x}');reset();values=seed();w(0,value,1)
        if value&1:values=[0]*7
        else:values[0]=value&0x42
        all_regs(values);flag(False);finish()
    for enabled in range(2):
        for old_run in range(2):
            for new_run in range(2):
                for new_enable in range(2):
                    for reserved in [0,0xBC]:
                        start(f'ctrl-enable-{enabled}-run{old_run}{new_run}-new{new_enable}-r{reserved:02x}')
                        reset();values=seed();w(0,(old_run<<6)|(enabled<<1),1);clear()
                        w(0,(new_run<<6)|(new_enable<<1)|reserved,1)
                        values[0]=((old_run if enabled else new_run)<<6)|(new_enable<<1)
                        # C0 control capture: global CTRL rejection is quiet,
                        # like LUT-local masking, unlike SEQ register access.
                        all_regs(values);flag(False);finish()
    for old_run in range(2):
        for new_run in range(2):
            for new_enable in range(2):
                for reserved in [0,0xBC]:
                    start(f'ctrl-holdout-run{old_run}{new_run}-new{new_enable}-r{reserved:02x}')
                    reset();values=seed(variant=1);w(0,(old_run<<6)|2,1);clear()
                    w(0,(new_run<<6)|(new_enable<<1)|reserved,1)
                    values[0]=(old_run<<6)|(new_enable<<1)
                    all_regs(values);flag(False);finish()
    for old_run in range(2):
        for new_run in range(2):
            for new_enable in range(2):
                for reserved in [0,0xBC]:
                    start(f'ctrl-swrst-run{old_run}{new_run}-new{new_enable}-r{reserved:02x}')
                    reset();seed(15);w(0,(old_run<<6)|2,1);clear()
                    w(0,(new_run<<6)|(new_enable<<1)|reserved|1,1)
                    all_regs([0]*7);flag(False);finish()
    # Whole SEQ register access, including equal and reserved-only writes,
    # while the associated even LUT, odd LUT and other pair vary independently.
    for pair in range(2):
        for global_on in range(2):
            for topology in range(16):
                for equal in range(2):
                    for reserved in [0,0xF0]:
                        start(f'equal-seq-p{pair}-g{global_on}-l{topology:02x}-e{equal}-r{reserved:02x}')
                        reset();values=seed(topology);w(0,global_on<<1,1);values[0]=global_on<<1;clear()
                        value=values[1+pair] if equal else (4 if pair==0 else 2)
                        w(4+pair,value|reserved,1)
                        protected=bool(topology&(1<<(pair*2)))
                        if not protected:values[1+pair]=value
                        all_regs(values);flag(protected);finish()
    # Independent equal-value holdout: every defined SEQSEL mode, with its
    # even LUT enabled/disabled, both global states and reserved-bit controls.
    for pair in range(2):
        for global_on in range(2):
            for enabled in range(2):
                for mode in range(5):
                    for reserved in [0,0xF0]:
                        start(f'seq-holdout-p{pair}-g{global_on}-en{enabled}-m{mode}-r{reserved:02x}')
                        reset();values=seed();w(4+pair,mode,1);values[1+pair]=mode
                        even=pair*2;values[3+even]|=enabled<<1;w(8+4*even,values[3+even])
                        w(0,global_on<<1,1);values[0]=global_on<<1;clear()
                        w(4+pair,mode|reserved,1);all_regs(values);flag(bool(enabled));finish()
    # The previously observed quiet LUT-local rule is checked independently
    # on all aligned lanes with both equal and changed configuration data.
    for n in range(4):
        for global_on in range(2):
            for width,lanes in [(1,range(4)),(2,range(0,4,2)),(4,[0])]:
                for lane in lanes:
                    for new_enable in ([0,1] if lane==0 else [1]):
                        for equal in range(2):
                            start(f'equal-lut-n{n}-g{global_on}-w{width}-b{lane}-new{new_enable}-e{equal}')
                            reset();values=seed(1<<n);w(0,global_on<<1,1);values[0]=global_on<<1;clear()
                            candidate=values[3+n] if equal else 0xC3400010
                            candidate=(candidate&~2)|(new_enable<<1)
                            lane_mask=(1<<(8*width))-1;w(8+4*n+lane,(candidate>>(8*lane))&lane_mask,width)
                            if lane==0:values[3+n]=(values[3+n]&~2)|(new_enable<<1)
                            all_regs(values);flag(False);finish()
    reset();all_regs([0]*7)
    if len(reads)>6550 or len(ops)>16384:raise ValueError('CCL control capture budget exceeded')
    plan.update(app='cclctrl',contract_profile='control-boundaries/1',operations=ops,scenarios=scenarios,observations=len(reads),expected_values=reads,
        contract_sha256=hashlib.sha256(json.dumps(ops,separators=(',',':')).encode()).hexdigest(),
        expected_line=f'ccl-control: CTRL-byte-patterns=256 LUTs=4 pairs=2 observations={len(reads)} operations={len(ops)}',
        summary=f'cclctrl: {len(reads)} CTRL-mask and equal/global/lane protection observations checked',
        source='DS60001632H pp.62,898-901: CTRL masks/reset and enable protection. Exact C0 capture shows quiet CTRL/LUT rejection and reporting SEQ accesses, including equal/reserved-only writes. Retain the blanket PAC-prose conflict; independent configurations/all valid SEQSEL modes are holdout controls.',
        scope='Independent native CTRL masks, global enable/SWRST and equal/reserved-only SEQ/LUT lane access/error controls; no pin remux, persistent locks or full clock/sleep/debug/electrical qualification.')
    return plan


def write_header(plan,destination):
    if plan.get('schema')!='pp-ccl-register-plan/1' or not 1<=len(plan['operations'])<=16384 or not 1<=plan['observations']<=8192:
        raise ValueError('Invalid bounded CCL register contract')
    if plan['pac_mask']!=1<<22 or plan['pac_irq']!=0:raise ValueError('CCL PAC binding/mask changed')
    count=0
    for op in plan['operations']:
        kind,off,width=op['kind'],op['offset'],op['width']
        if kind not in range(7) or type(kind) is not int:raise ValueError('Invalid CCL operation')
        if kind in [0,1]:
            if not ((off in [0,4,5] and width==1) or (8<=off<24 and width in [1,2,4] and off%width==0 and off//4==(off+width-1)//4)):
                raise ValueError('CCL operation escapes reviewed register lanes')
        elif off!=0 or width!=(4 if kind in [4,5] else 0):raise ValueError('Invalid reversible PAC operation')
        if kind in [4,5] and (op['mask']!=plan['pac_mask'] or op['value'] not in [0,plan['pac_mask']]):raise ValueError('CCL PAC observation mask changed')
        if any(type(op[k]) is not int or not 0<=op[k]<=0xFFFFFFFF for k in ['value','mask']):raise ValueError('CCL operation exceeds its width')
        count+=kind in [1,4,5]
    if count!=plan['observations']:raise ValueError('CCL observation count changed')
    app=plan.get('app','cclregs')
    if app not in ['cclregs','cclctrl']:raise ValueError('Unreviewed CCL register app')
    c=plan['bindings']['CCL'];lines=['/* Generated reviewed CCL register operations; no arbitrary peripheral addresses. */',
        '#ifndef PP_CCL_REGISTER_PLAN_H','#define PP_CCL_REGISTER_PLAN_H','#include <stddef.h>',
        f'_Static_assert(CCL_BASE_ADDRESS == {hex(c["base"])}U && CCL_INSTANCE_ID == 86 && CCL_GCLK_ID == 40, "CCL binding changed");',
        '_Static_assert(CCL_LUT_NUM == 4 && CCL_SEQ_NUM == 2, "CCL geometry changed");',
        '_Static_assert(offsetof(ccl_registers_t, CCL_CTRL) == 0 && sizeof(((ccl_registers_t*)0)->CCL_CTRL) == 1, "CCL CTRL layout changed");',
        '_Static_assert(offsetof(ccl_registers_t, CCL_SEQCTRL) == 4 && sizeof(((ccl_registers_t*)0)->CCL_SEQCTRL) == 2, "CCL SEQ layout changed");',
        '_Static_assert(offsetof(ccl_registers_t, CCL_LUTCTRL) == 8 && sizeof(((ccl_registers_t*)0)->CCL_LUTCTRL) == 16, "CCL LUT layout changed");',
        f'_Static_assert(CCL_LUTCTRL_Msk == {hex(LUT_MASK)}U && CCL_CTRL_Msk == 0x43 && CCL_SEQCTRL_Msk == 15, "CCL masks changed");',
        f'_Static_assert(MCLK_APBCMASK_CCL_Msk == {hex(plan["ccl_apbc_mask"])}U, "CCL gate changed");',
        f'_Static_assert(PAC_BASE_ADDRESS == {hex(plan["bindings"]["PAC"]["base"])}U && PAC_IRQn == {plan["pac_irq"]}, "PAC binding changed");',
        f'#define PP_CCL_REGISTER_OBSERVATIONS {plan["observations"]}U',
        f'#define PP_CCL_REGISTER_APP {json.dumps(app)}',
        f'#define PP_CCL_REGISTER_LINE {json.dumps(plan["expected_line"])}',
        f'#define PP_CCL_REGISTER_SUMMARY {json.dumps(plan["summary"])}',
        f'#define PP_CCL_PAC_BIT {hex(plan["pac_mask"])}U',
        'static const struct { uint8_t kind,width;uint16_t offset;uint32_t value,mask; } pp_ccl_ops[] = {']
    lines += [f'{{{o["kind"]},{o["width"]},{o["offset"]},{hex(o["value"])}U,{hex(o["mask"])}U}},' for o in plan['operations']]
    lines += ['};','#endif',''];Path(destination).write_text('\n'.join(lines),encoding='utf8')
