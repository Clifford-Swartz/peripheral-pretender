"""Reviewed TCC waveform-extension paths into every CCL input selector."""
import hashlib,json
from pathlib import Path
from .ccl_fixture import ccl_logic_plan,write_ccl_logic_header
from .board_modes import load as load_modes

GROUPS=['matrix','polarity','drive-inversion','pattern','dead-time-swap','combined-order','consumer-controls']
GEOMETRY=[dict(channels=4,outputs=8,otmx=True,pattern=True,dti=True,swap=True),
          dict(channels=2,outputs=4,otmx=False,pattern=True,dti=False,swap=False),
          dict(channels=2,outputs=2,otmx=False,pattern=False,dti=False,swap=False)]


def output_level(case,geometry):
    """Static NPWM channel bits through the documented extension order."""
    g=geometry[case['lut']%3];wo=case['input']%g['outputs'];cc=g['channels']
    cmp=(case['compare']^case['polarity'])&((1<<cc)-1);mode=case['matrix'] if g['otmx'] else 0
    channel=wo%cc if mode==0 else wo%(cc//2) if mode==1 else 0 if mode==2 else int(wo!=0)
    value=(cmp>>channel)&1
    if g['dti'] and case['deadtime']&(1<<wo) and case['swap']&(1<<wo):value^=1
    if g['pattern'] and case['pge']&(1<<wo):value=(case['pgv']>>wo)&1
    return value^((case['inversion']>>wo)&1)


def observed_words(case,geometry):
    n=case['lut']%3;g=geometry[n];ccmask=(1<<g['channels'])-1;omask=(1<<g['outputs'])-1
    cmp=(case['compare']^case['polarity'])&ccmask;mode=case['matrix'] if g['otmx'] else 0
    pol=case['polarity']&ccmask;swap=case['swap'] if g['swap'] else 0;dti=case['deadtime'] if g['dti'] else 0
    pge=case['pge']&omask if g['pattern'] else 0;pgv=case['pgv']&omask if g['pattern'] else 0
    level=output_level(case,geometry);bg=1-level
    plane=sum(((cmp&1) if source==n else bg)<<source for source in range(3))
    main=(level^case['invert'])|14|(cmp<<4)|(mode<<8)|(pol<<10)|(swap<<14)|(dti<<18)|(plane<<22)
    words=[main,pge|(pgv<<8)|((case['inversion']&omask)<<16)]
    if case['group']==6:
        on=(level^case['invert'])|14
        # Source remains enabled; no assertion about a disabled/floating TCC.
        words.append(sum(v<<(4*k) for k,v in enumerate([on,6,on,10,on,2,on])))
    return words,bg


def ccl_tcc_plan(board,revision,root):
    plan=ccl_logic_plan(board,revision,root);review=load_modes(board,revision,Path(root))
    if 'tcc-source-routing' not in {m['id'] for m in review['plans']['CCL']['modes']}:raise ValueError('CCL TCC routes need source review')
    for n,g in enumerate(GEOMETRY):
        p=plan['bindings'][f'TCC{n}']['params']
        want={'CC_NUM':str(g['channels']),'OW_NUM':str(g['outputs']),'OTMX':str(int(g['otmx'])),
              'PG':str(int(g['pattern'])),'DTI':str(int(g['dti'])),'SWAP':str(int(g['swap']))}
        if any(p.get(k)!=v for k,v in want.items()):raise ValueError('TCC optional-unit geometry needs review')
    cases=[];offset=0
    def add(group,n,x,invert,compare,**kwargs):
        nonlocal offset
        c=dict(group=group,lut=n,input=x,invert=invert,compare=compare,matrix=0,polarity=0,pge=0,pgv=0,inversion=0,deadtime=0,swap=0)
        c.update(kwargs);words,bg=observed_words(c,GEOMETRY);c['background']=bg
        c['id']=f'{GROUPS[group]}-n{n}-x{x}-i{invert}-p{compare:x}-m{c["matrix"]}-pol{c["polarity"]:x}-pge{c["pge"]:x}-pgv{c["pgv"]:x}-inv{c["inversion"]:x}-dt{c["deadtime"]:x}-s{c["swap"]:x}'
        c.update(expected=words,observation_start=offset,observation_end=offset+len(words));offset+=len(words);cases.append(c)
    for n in range(4):
        g=GEOMETRY[n%3];cc=g['channels'];outs=g['outputs'];cm=(1<<cc)-1;om=(1<<outs)-1
        for x in range(3):
            wo=x%outs
            for inv in range(2):
                for mode in range(4):
                    for p in range(1<<cc):add(0,n,x,inv,p,matrix=mode)
                for pol in [*(1<<c for c in range(cc)),cm]:
                    for mode in (range(4) if g['otmx'] else [0]):
                        for p in [0,cm]:add(1,n,x,inv,p,matrix=mode,polarity=pol)
                masks=([0,*(1<<w for w in range(outs)),om,0x55,0xAA] if n%3==0 else
                       [128,1,2,4,8,15,5,10] if n%3==1 else [0,1,2,3,4,128])
                for mask in masks:
                    for p in [0,cm]:add(2,n,x,inv,p,inversion=mask)
                masks=([0,*(1<<w for w in range(outs)),om,0x55&om,0xAA&om] if g['pattern'] else [0,255,1<<wo])
                for pge in masks:
                    for pgv in ([0,om] if pge else [0]):
                        for p in [0,cm]:add(3,n,x,inv,p,pge=pge,pgv=pgv)
                if g['dti']:
                    for p in [0,cm,1<<wo,cm^(1<<wo)]:
                        for swap in [0,1<<wo]:add(4,n,x,inv,p,deadtime=1<<wo,swap=swap)
                    for p in [0,cm]:
                        for value in [0,1]:
                            for driver in [0,1]:add(5,n,x,inv,p,matrix=2,deadtime=1<<wo,swap=1<<wo,pge=1<<wo,pgv=value<<wo,inversion=driver<<wo)
                for p in [0,cm]:add(6,n,x,inv,p)
    access=[[0]*15 for _ in range(3)]
    for c in cases:
        for n,g in enumerate(GEOMETRY):
            if not (g['otmx'] or g['dti']):access[n][3]+=1
            if not g['pattern']:access[n][7]+=1
        n=c['lut']%3;g=GEOMETRY[n]
        if not (g['otmx'] or g['dti']):access[n][10]+=1
        if not g['pattern']:access[n][12]+=1
    plan.update(schema='pp-ccl-tcc-plan/1',app='ccltcc',geometry=[dict(g) for g in GEOMETRY],groups=list(GROUPS),cases=cases,observations=offset,
        access_stages=['disable','reset','write-wave','write-wexctrl','write-drvctrl','write-per','write-cc','write-patt','enable','read-status','read-wexctrl','read-wave','read-patt','read-drvctrl','read-control'],
        expected_access_counts=access,expected_first_access=[0,1,3,1<<(plan['bindings']['TCC1']['pac_id']-64)],
        settle_us=40,constant_pwm=dict(period=127,low_compare=0,high_compare=255),deadtime_ticks=dict(low=5,high=3),
        control_phases=['enabled','lut-off','lut-on','ccl-off','ccl-on','ccl-reset','routed-again'],
        word_layout=[dict(output=[0,1],source_enable=[1,1],ccl_enable=[2,1],lut_enable=[3,1],compare=[4,4],matrix=[8,2],polarity=[10,4],swap=[14,4],deadtime_enable=[18,4],all_source_CMP0=[22,3]),
                     dict(pattern_enable=[0,8],pattern_value=[8,8],output_inversion=[16,8])],
        capture_order='CCL pad before TCC register reads; independent nonselected sources drive the opposite level',
        expected_line=f'ccl-tcc: LUTs=4 sources=TCC0,TCC1,TCC2,TCC0 cases={len(cases)} values={offset} outputs=PA07,PA11,PA25; LUT3 via LINK2',
        summary=f'ccltcc: {len(cases)} source/matrix/pattern/inversion cases and {offset} raw observations checked',
        source='DS60001632H pp.831-834 waveform extension,892-893 CCL source mapping/TCC2 WO0 reuse; exact DFP1.3.221 optional-unit geometry.',
        scope='Every TCC-to-LUT selector and reduced output alias, independent static compare patterns, matrix/channel polarity, pattern and final inversion, settled DTI/SWAP order and consumer disable/reset. Known absent native WEXCTRL/PATT access responses are counted/cleared/checked separately. No exact phase/dead-time measurement, disabled/floating source level, external waveform/pad, fault, sleep/debug or full TCC/CCL/electrical qualification.')
    plan['contract_sha256']=hashlib.sha256(json.dumps(cases,separators=(',',':')).encode()).hexdigest()
    validate_ccl_tcc_plan(plan);return plan


def validate_ccl_tcc_plan(plan):
    if (plan.get('schema')!='pp-ccl-tcc-plan/1' or plan.get('app')!='ccltcc' or
        (plan.get('board'),plan.get('device'),plan.get('revision'))!=('ev29g58a','pic32cm5164jh01048',2) or plan['geometry']!=GEOMETRY or
        plan['outputs']!=[dict(lut=n,pad=f'PA{pin:02}',group=0,pin=pin,pmux=8) for n,pin in enumerate([7,11,25])] or plan['lut_observers']!=[0,1,2,2] or
        plan['settle_us']!=40 or plan['constant_pwm']!=dict(period=127,low_compare=0,high_compare=255) or plan['deadtime_ticks']!=dict(low=5,high=3)):
        raise ValueError('Unreviewed CCL TCC identity/geometry/observer')
    offset=0;counts=[0]*7;ids=set()
    for c in plan['cases']:
        fields=['group','lut','input','invert','compare','matrix','polarity','pge','pgv','inversion','deadtime','swap','background']
        if any(type(c[k]) is not int or not 0<=c[k]<=255 for k in fields):raise ValueError('Invalid TCC case field')
        if not (c['group']<7 and c['lut']<4 and c['input']<3 and c['invert']<2 and c['matrix']<4):raise ValueError('Invalid TCC case geometry')
        g=GEOMETRY[c['lut']%3];mask=(1<<g['channels'])-1
        if c['compare']&~mask or c['polarity']&~mask or (c['deadtime']|c['swap'])&~15 or (not g['dti'] and (c['deadtime'] or c['swap'])):raise ValueError('Invalid reduced TCC case')
        words,bg=observed_words(c,GEOMETRY)
        if c['expected']!=words or c['background']!=bg or c['observation_start']!=offset or c['observation_end']!=offset+len(words):raise ValueError('TCC case oracle/span changed')
        offset+=len(words);counts[c['group']]+=1;ids.add(c['id'])
    if (counts!=[960,552,456,792,96,96,48] or len(ids)!=3000 or offset!=6048 or plan['observations']!=offset or
        hashlib.sha256(json.dumps(plan['cases'],separators=(',',':')).encode()).hexdigest()!=plan['contract_sha256']):raise ValueError('TCC observation contract changed')
    source_cases=[sum(c['lut']%3==n for c in plan['cases']) for n in range(3)]
    access=[[0]*15 for _ in range(3)];access[1][3]=access[2][3]=access[2][7]=len(plan['cases'])
    access[1][10]=source_cases[1];access[2][10]=access[2][12]=source_cases[2]
    if plan['expected_access_counts']!=access or plan['expected_first_access']!=[0,1,3,1024]:raise ValueError('TCC absent-register access contract changed')


def write_ccl_tcc_header(plan,destination):
    validate_ccl_tcc_plan(plan);write_ccl_logic_header(plan,destination)
    keys=['group','lut','input','invert','compare','matrix','polarity','pge','pgv','inversion','deadtime','swap','background']
    lines=['#ifndef PP_CCL_TCC_PLAN_H','#define PP_CCL_TCC_PLAN_H',f'#define PP_CCL_TCC_VALUES {plan["observations"]}U',
        f'#define PP_CCL_TCC_SETTLE {plan["settle_us"]}U','#define PP_CCL_TCC_SUMMARY '+json.dumps(plan['summary']),
        'static const struct { uint8_t group,n,x,invert,compare,matrix,polarity,pge,pgv,inversion,deadtime,swap,background; } tt_cases[] = {']
    lines+=['{'+','.join(str(c[k]) for k in keys)+'},' for c in plan['cases']]
    lines+=['};','static const uint32_t tt_expect[] = {']
    lines += [','.join(hex(v)+'U' for v in c['expected'])+',' for c in plan['cases']]
    lines += ['};','static const uint32_t tt_access_expected[3][15] = {']
    lines += ['{'+','.join(str(v)+'U' for v in row)+'},' for row in plan['expected_access_counts']]
    lines += ['};','#endif','']
    with Path(destination).open('a',encoding='utf8') as stream:stream.write('\n'.join(lines))
