"""Generate safe exact-descriptor Cortex-M0+ core/MPU fixture bindings."""
import json
from pathlib import Path
from .board_modes import load as load_modes
from .identity_fixture import dsu_identity_plan


def core_mpu_plan(board,revision,root):
    root=Path(root);review=load_modes(board,revision,root)
    if not review or not review['applicable']:raise ValueError('Core fixture needs an exact-revision review')
    policy=review['spec'].get('fixture_routes',{}).get('core_mpu',{})
    if policy.get('architecture')!='armv6-m' or policy.get('mpu_regions')!=8 or policy.get('systick_clock')!='CLK_CPU':
        raise ValueError('Core fixture needs reviewed architecture/MPU/clock policy')
    bindings={}
    for name,ip in [('SystemControl','systemcontrol'),('SysTick','systick'),('NVIC','nvic'),('MPU','mpu')]:
        b=review['plans'].get(name,{}).get('peripheral_binding',{})
        if (b.get('ip'),b.get('ip_version'))!=(ip,'1.0.0') or 'CORE' not in b.get('flags',[]):raise ValueError('Core fixture needs compatible '+name)
        bindings[name]=b
    d=json.loads((root/'devices'/(review['spec']['device']+'.json')).read_text());core=d['core']
    if core.get('mpu_present') is not True or core.get('vtor_present') is not True or core.get('num_irq')!=32 or core.get('nvic_prio_bits')!=2 or core.get('cm0p_rev')!=1:
        raise ValueError('Adapt fixture to exact core geometry/options')
    if type(core.get('cpuid')) is not int or core['cpuid']!=0x410CC601:raise ValueError('Adapt fixture to exact core CPUID/revision')
    memory={}
    for name in ['FLASH','DRAM']:
        regions=[m for m in d['memory'] if m['name']==name and m['exec']]
        if len(regions)!=1:raise ValueError('Core fixture needs one complete executable '+name)
        m=regions[0];size=m['size'];base=m['base']
        if type(size) is not int or size<256 or size&(size-1) or base&(size-1):raise ValueError('Adapt full-memory MPU alignment/geometry')
        memory[name]=dict(base=base,size=size,size_log2=size.bit_length()-1)
    if memory['FLASH']['base']!=0 or memory['DRAM']['base']!=0x20000000:raise ValueError('Adapt fixture memory map')
    irq={}
    for role in ['low','high']:
        name=policy.get(role+'_irq_source');b=review['plans'].get(name,{}).get('peripheral_binding',{});i=b.get('irq') or {}
        if not i.get('name') or type(i.get('line')) is not int or not 0<=i['line']<core['num_irq'] or i.get('shared'):
            raise ValueError('Core fixture needs reviewed independent inactive IRQ sources')
        irq[role]=dict(instance=name,line=i['line'],cmsis=i['name']+'_IRQn',handler=i['name']+'_Handler')
    if irq['low']['line']==irq['high']['line']:raise ValueError('Core fixture IRQ sources must be independent')
    identity=dsu_identity_plan(board,revision,root)
    return dict(schema='pp-core-mpu-plan/1',board=board,device=review['spec']['device'],revision=revision,identity=identity,mode_plan=identity['mode_plan'],bindings=bindings,core=core,memory=memory,irq=irq,policy=policy,
        expected_line=f"core-plan: irq={core['num_irq']} prio_bits={core['nvic_prio_bits']} mpu=8 flash={memory['FLASH']['size']} ram={memory['DRAM']['size']} low={irq['low']['instance']}/{irq['low']['line']} high={irq['high']['instance']}/{irq['high']['line']}",
        scope='Exact descriptor geometry and inactive software-pending vectors; full memory mapping protects the entire stack. No peripheral acquisition, security/fuse write or complete core qualification.')


def write_core_mpu_header(plan,destination):
    b=plan['bindings'];lines=['/* Generated reviewed complete core/MPU map. */','#ifndef PP_CORE_PLAN_H','#define PP_CORE_PLAN_H','#define PP_CORE_PLAN_PRESENT 1']
    for macro,name in [('SCS_BASE','SystemControl'),('SysTick_BASE','SysTick'),('NVIC_BASE','NVIC'),('MPU_BASE','MPU')]:
        lines.append(f'_Static_assert({macro} == {hex(b[name]["base"])}U, "Core SDK binding changed");')
    # This DFP omits __CM0PLUS_REV. CPUID is checked at runtime, not guessed
    # from an absent SDK macro or CMSIS's optional default.
    lines += ['_Static_assert(__MPU_PRESENT == 1 && __VTOR_PRESENT == 1 && __NVIC_PRIO_BITS == 2, "Core SDK options changed");',
              '#define PP_CORE_CPUID '+hex(plan['core']['cpuid'])+'U']
    for name,mem in plan['memory'].items():
        for suffix,key in [('BASE','base'),('SIZE','size'),('LOG2','size_log2')]:lines.append(f'#define PP_CORE_{name}_{suffix} {hex(mem[key])}U')
    for role,i in plan['irq'].items():
        lines += [f'_Static_assert({i["cmsis"]} == {i["line"]}, "Core IRQ binding changed");',f'#define PP_CORE_{role.upper()}_IRQ {i["cmsis"]}',f'#define PP_CORE_{role.upper()}_HANDLER {i["handler"]}']
    lines += ['#define PP_CORE_IRQ_COUNT 32U','#define PP_CORE_MPU_REGIONS 8U','#define PP_CORE_PLAN_LINE '+json.dumps(plan['expected_line']),'#endif','']
    Path(destination).write_text('\n'.join(lines),encoding='utf8')
