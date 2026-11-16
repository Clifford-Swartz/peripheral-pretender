"""Derive an initialized scratch-only SRAM ECC fixture from an exact review."""
import json
from pathlib import Path
from .board_modes import load as load_modes
from .identity_fixture import dsu_identity_plan


def sram_ecc_plan(board,revision,root):
    root=Path(root);review=load_modes(board,revision,root)
    if not review or not review['applicable']:
        raise ValueError('SRAM ECC fixture needs an exact-revision source review')
    binding=review['plans'].get('MCRAMC',{}).get('peripheral_binding',{})
    if (binding.get('ip'),binding.get('ip_version'))!=('mcramc_03727','3a0'):
        raise ValueError('SRAM ECC fixture needs reviewed MCRAMC03727 3a0')
    if binding.get('irq')!={'line':5,'name':'MCRAMC','input':0,'shared':False} or binding.get('pac_id')!=12:
        raise ValueError('Adapt SRAM ECC fixture to exact interrupt/PAC bindings')
    d=json.loads((root/'devices'/(review['spec']['device']+'.json')).read_text(encoding='utf8'))
    ram=[m for m in d['memory'] if m.get('type')=='ram' and m.get('address_space','base')=='base']
    if len(ram)!=1 or ram[0]['base']!=0x20000000 or ram[0]['size']!=0x10000:
        raise ValueError('Adapt SRAM ECC fixture to exact reviewed single64KiB SRAM geometry')
    modes={m['id'] for m in review['plans']['MCRAMC']['modes']}
    if not {'word-initialization','sec-data','sec-parity','ded-fault','scrub-writeback','interrupts'}<=modes:
        raise ValueError('SRAM ECC scratch/decoder/injection/error modes need a source review')
    identity=dsu_identity_plan(board,revision,root)
    line=f"ram-fixture: base=0x{ram[0]['base']:08X} bytes={ram[0]['size']} irq={binding['irq']['line']} pac={binding['pac_id']}"
    return dict(schema='pp-sram-ecc-plan/1',board=board,device=review['spec']['device'],revision=revision,identity=identity,
                memory=ram[0],peripheral_binding=binding,expected_line=line,mode_plan=identity['mode_plan'],
                scope='Initialized owned scratch only; exact DID guard, bounded fault recovery, decoder/injection cleanup. No stack/code/random SRAM injection, persistent writes, full SRAM/master/sleep/debug/PVT qualification.')


def write_sram_ecc_header(plan,destination):
    b=plan['peripheral_binding'];ram=plan['memory']
    lines=['/* Generated reviewed scratch SRAM ECC fixture; do not hand-edit. */','#ifndef PP_MCRAM_PLAN_H','#define PP_MCRAM_PLAN_H',
      '#define PP_MCRAM_PLAN_PRESENT 1',f'#define PP_RAM_BASE {hex(ram["base"])}U',f'#define PP_RAM_BYTES {ram["size"]}U',
      f'_Static_assert(MCRAMC_BASE_ADDRESS == {hex(b["base"])}U, "MCRAMC SDK base changed");',
      f'_Static_assert(MCRAMC_INSTANCE_ID == {b["pac_id"]}, "MCRAMC SDK PAC binding changed");',
      f'_Static_assert(MCRAMC_IRQn == {b["irq"]["line"]}, "MCRAMC SDK IRQ binding changed");',
      '#define PP_RAM_PLAN_LINE '+json.dumps(plan['expected_line']),'#endif','']
    Path(destination).write_text('\n'.join(lines),encoding='utf8')


def sram_master_plan(board,revision,root):
    sram=sram_ecc_plan(board,revision,root);review=load_modes(board,revision,root)
    bindings={n:review['plans'].get(n,{}).get('peripheral_binding',{}) for n in ['DSU','DMAC']}
    if (bindings['DSU'].get('ip'),bindings['DSU'].get('ip_version'),bindings['DSU'].get('pac_id'))!=('dsu_u2209','3.0.0',33):
        raise ValueError('SRAM master fixture needs reviewed DSU U2209 3.0.0/PAC33')
    dma=bindings['DMAC']
    if ((dma.get('ip'),dma.get('ip_version'),dma.get('pac_id'))!=('dmac_u2223','2.4.0',35) or
        dma.get('params',{}).get('CH_NUM')!='12' or dma.get('irq')!={'line':7,'name':'DMAC','input':0,'shared':False}):
        raise ValueError('Adapt SRAM master fixture to exact reviewed DMA channel/IRQ/PAC binding')
    return dict(schema='pp-sram-master-plan/1',sram=sram,bindings=bindings,
                expected_line='ram-masters: dsu_crc=U2209 dma_channels=12 dma_irq=7 dma_pac=35',
                scope='Owned initialized SRAM only, DSU internal CRC and DMA0 data/descriptor error checks; other masters/debugger/unaligned/bus timing and full-mode qualification remain separate.')


def write_sram_master_header(plan,destination):
    bindings=plan['bindings']
    lines=['/* Generated reviewed SRAM DSU/DMA fixture; do not hand-edit. */','#ifndef PP_RAM_MASTER_PLAN_H','#define PP_RAM_MASTER_PLAN_H',
           '#define PP_RAM_MASTER_PLAN_PRESENT 1',
           f'_Static_assert(DSU_BASE_ADDRESS == {hex(bindings["DSU"]["base"])}U, "DSU SDK base changed");',
           f'_Static_assert(DMAC_BASE_ADDRESS == {hex(bindings["DMAC"]["base"])}U, "DMAC SDK base changed");',
           '_Static_assert(DSU_INSTANCE_ID == 33, "DSU PAC binding changed");',
           '_Static_assert(DMAC_INSTANCE_ID == 35, "DMAC PAC binding changed");',
           '_Static_assert(DMAC_CH_NUM == 12, "DMAC channel count changed");',
           '_Static_assert(DMAC_IRQn == 7, "DMAC IRQ binding changed");',
           '#define PP_RAM_MASTER_LINE '+json.dumps(plan['expected_line']),'#endif','']
    Path(destination).write_text('\n'.join(lines),encoding='utf8')
