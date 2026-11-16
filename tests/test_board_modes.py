"""Prospective reviews expand work without inventing peripheral coverage."""
from copy import deepcopy
import json
from pathlib import Path
import shutil

import pytest

from scripts.prepare_board_goal import ROOT, prepare, validate
from tools.pp.board_modes import load


def test_family_reviews_bind_all_exact_instances_and_no_passing_modes():
    review=load('ev29g58a',2,ROOT)
    assert review['applicable'] and len(review['plans'])==53
    for name,plan in review['plans'].items():
        count={'sercom_u2201':18,'can_u2003':17,'tc_u2249':18,'tcc_u2213':22,'rstc_u2239':7,'port_u2210':8,'divas_u2258':9,'eic_u2254':15,'evsys_u2256':14,'adc_u2247':25,'wdt_u2251':16,'rtc_03608':17,'dmac_u2223':22,'gclk_u2122':14,'mclk_u2234':10,'osc32kctrl_u2246':13,'oscctrl_u2119':15,'supc_u2117':11,'pm_u2240':10,'freqm_u2257':13,'pac_u2120':14,'dsu_u2209':15,'mcramc_03727':14,'nvmctrl_03929':18,'ac_u2245':21,'dac_u2214':20,'ccl_u2225':19,'systemcontrol':11,'systick':10,'nvic':10,'mpu':12,'mtb_u2002':12,'ptc_03795':12,'icm_u2010':15,'pdec_u2263':17,'smbist_03788':8,'fuses_03929':8}[plan['peripheral_binding']['ip']]
        assert len(plan['modes'])==count
        assert all(m['status']=='todo' for m in plan['modes'])
        if plan['peripheral_binding']['ip'] in ['sercom_u2201','can_u2003','tc_u2249','tcc_u2213','adc_u2247']:
            assert plan['peripheral_binding']['pin_options'] and plan['peripheral_binding']['dma_triggers']
        assert 'params' in plan['peripheral_binding'] and 'events' in plan['peripheral_binding']
        assert plan['fixture_policy'] and plan['mode_plan_ref']['sha256']
        assert (ROOT/plan['mode_plan_ref']['path']).is_file()
    goal=prepare('ev29g58a','dedicated',revision=2)
    reviewed=[t for t in goal['tasks'] if t.get('mode_plan_ref')]
    assert len(reviewed)==53 and sum(len(t['modes']) for t in reviewed)==832
    assert all(t['status']=='todo' and not t['evidence'] for t in reviewed)
    assert 'tools/pp_web/boards/ev29g58a/mode-plan.json' in goal['input_sha256']
    assert goal['tasks'][0]['catalog_facts']['physical_qualification_complete'] is False
    validate(goal)


def test_core_reviews_and_bus_aliases_seed_without_inheriting_passes():
    plans=load('ev29g58a',2,ROOT)['plans']
    assert plans['PORT']['peripheral_binding']['alias']['base']==0x60000000
    assert plans['DIVAS']['peripheral_binding']['alias']['base']==0x60000200
    assert plans['DIVAS']['peripheral_binding']['pac_id']==-1 and plans['DIVAS']['peripheral_binding']['irq'] is None
    assert plans['RSTC']['peripheral_binding']['pac_id']==3
    assert {m['id'] for m in plans['DIVAS']['modes']}=={'arithmetic','register-access','flags','bus-protection','operation-timing','clock-gating','sleep','reset-pending','invalid-iobus-triggers'}
    assert all(m['status']=='todo' for name in ['PORT','RSTC','DIVAS'] for m in plans[name]['modes'])


def test_timer_capabilities_shared_routes_and_optional_absence_are_explicit():
    plans=load('ev29g58a',2,ROOT)['plans']
    def present(name,mode):
        return next(m for m in plans[name]['modes'] if m['id']==mode)['applicability']['feature_present']
    assert present('TCC0','dead-time') and not present('TCC1','dead-time') and not present('TCC2','dead-time')
    assert present('TCC1','pattern-generation') and not present('TCC2','pattern-generation')
    assert present('TCC1','dithering') and not present('TCC2','dithering')
    assert present('TC0','count32-master') and present('TC1','count32-slave')
    assert not present('TC5','count32-master') and not present('TC5','count32-slave')
    assert plans['TC0']['peripheral_binding']['irq']['line']==plans['TC5']['peripheral_binding']['irq']['line']==20
    assert plans['TC0']['peripheral_binding']['irq']['input']!=plans['TC5']['peripheral_binding']['irq']['input']
    assert plans['TCC0']['peripheral_binding']['params']['SIZE']=='24' and plans['TCC2']['peripheral_binding']['params']['SIZE']=='16'
    assert plans['TC7']['peripheral_binding']['events']['generators']


def test_saved_queue_cannot_invent_an_optional_unit():
    goal=prepare('ev29g58a','dedicated',revision=2)
    row=next(t for t in goal['tasks'] if t['id']=='instance.TCC2')
    next(m for m in row['modes'] if m['id']=='dead-time')['applicability']['feature_present']=True
    with pytest.raises(ValueError,match='Retain every source-reviewed'):validate(goal)


def test_adc_host_client_roles_and_sparse_named_events_remain_explicit():
    plans=load('ev29g58a',2,ROOT)['plans']
    def present(name,mode):
        return next(m for m in plans[name]['modes'] if m['id']==mode)['applicability']['feature_present']
    assert present('ADC0','host-both') and present('ADC0','host-interleave')
    assert not present('ADC1','host-both') and not present('ADC1','host-interleave')
    assert present('ADC1','client-follow') and not present('ADC0','client-follow')
    assert plans['ADC0']['peripheral_binding']['dma_triggers']==[dict(id=42,instance='ADC0',param='DMAC_ID_RESRDY')]
    assert plans['ADC1']['peripheral_binding']['irq']['line']==26
    assert any(e['index']==68 and e['name']=='ADC0_RESRDY' for e in plans['ADC0']['peripheral_binding']['events']['generators'])
    assert any(e['index']==26 and e['name']=='EIC_EXTINT_10' for e in plans['EIC']['peripheral_binding']['events']['generators'])


def test_watchdog_rtc_dma_bindings_keep_conflicting_metadata_unqualified():
    plans=load('ev29g58a',2,ROOT)['plans']
    wdt=plans['WDT']['peripheral_binding'];rtc=plans['RTC']['peripheral_binding'];dma=plans['DMAC']['peripheral_binding']
    assert wdt['irq']['line']==1 and wdt['gclk_core']==-1 and not wdt['pin_options'] and not wdt['dma_triggers']
    assert rtc['irq']['line']==2 and rtc['params']['GPR_NUM']=='2' and not rtc['pin_options']
    assert rtc['params']['DMAC_ID_TIMESTAMP']=='62' and rtc['params']['NUM_OF_TAMPERS']=='1'
    conflict=next(m for m in plans['RTC']['modes'] if m['id']=='timestamp-tamper-source-conflict')
    assert conflict['status']=='todo' and 'Do not invent' in ' '.join(conflict['acceptance'])
    assert dma['irq']['line']==7 and dma['params']['CH_NUM']=='12' and dma['params']['EVIN_NUM']=='4'
    alwayson=next(m for m in plans['WDT']['modes'] if m['id']=='alwayson-readonly-offline')
    assert 'no physical ALWAYSON' in ' '.join(alwayson['acceptance'])


def test_analog_logic_review_retains_package_reductions_and_source_conflicts():
    plans=load('ev29g58a',2,ROOT)['plans'];ac=plans['AC']['peripheral_binding'];dac=plans['DAC']['peripheral_binding'];ccl=plans['CCL']['peripheral_binding']
    assert ac['params']['NUM_CMP']=='4' and ac['params']['PAIRS']=='2' and ac['irq']['line']==27
    assert not any(p['group']=='AIN' and p['index'] in [6,7] for p in ac['pin_options'])
    assert dac['dma_triggers']==[dict(id=45,instance='DAC',param='DMAC_ID_EMPTY')]
    assert any(e['name']=='PTC_STCONV' and e['index']==37 for e in dac['events']['users'])
    assert 'do not route PTC_STCONV37' in ' '.join(next(m for m in plans['DAC']['modes'] if m['id']=='event-edge-output')['acceptance'])
    assert 'write-only' in ' '.join(next(m for m in plans['DAC']['modes'] if m['id']=='data-right-left')['acceptance'])
    assert ccl['params']['LUT_NUM']=='4' and ccl['irq'] is None and not ccl['dma_triggers']
    assert not any(p['group']=='OUT' and p['index']==3 for p in ccl['pin_options'])
    assert {'logic-and-free-pad','other-luts-and-sequencer-pair1','advanced-inputs-and-glitches','loaded-pin-paths'}<={m['id'] for m in plans['CCL']['modes']}


@pytest.mark.parametrize('revision',[None,1])
def test_other_revision_does_not_inherit_c0_review(revision):
    assert not load('ev29g58a',revision,ROOT)['applicable']
    goal=prepare('ev29g58a','dedicated',revision=revision)
    assert not any(t.get('mode_plan_reviewed') for t in goal['tasks'])
    assert load('ev15n46a',2,ROOT) is None


@pytest.mark.parametrize('defect',['device','revision','descriptor','missing-instance','duplicate-instance',
                                  'duplicate-mode','passing','empty-acceptance','string-acceptance','source','ip-version','path','capability'])
def test_review_input_drift_and_invented_coverage_are_refused(tmp_path,defect):
    folder=tmp_path/'tools/pp_web/boards/ev29g58a';folder.mkdir(parents=True)
    (tmp_path/'devices').mkdir()
    shutil.copy2(ROOT/'devices/pic32cm5164jh01048.json',tmp_path/'devices')
    board=json.loads((ROOT/'tools/pp_web/boards/ev29g58a/board.json').read_text())
    plan=json.loads((ROOT/'tools/pp_web/boards/ev29g58a/mode-plan.json').read_text())
    family=plan['families'][0];mode=family['modes'][0]
    if defect=='device': plan['device']='pic32cm5164jh01100'
    if defect=='revision': plan['revisions']=[0]
    if defect=='descriptor': (tmp_path/'devices/pic32cm5164jh01048.json').write_text('{}')
    if defect=='missing-instance': family['instances'].pop()
    if defect=='duplicate-instance': family['instances'].append('SERCOM0')
    if defect=='duplicate-mode': family['modes'].append(deepcopy(mode))
    if defect=='passing': mode['status']='passed'
    if defect=='empty-acceptance': mode['acceptance']=[]
    if defect=='string-acceptance': mode['acceptance']='claims are not a checklist'
    if defect=='source': mode['sources']=['unreviewed']
    if defect=='ip-version': family['ip_version']='wrong'
    if defect=='path': board['qualification_mode_plan']='../secret.json'
    if defect=='capability': mode['requires_params']={'NONEXISTENT':'1'}
    (folder/'board.json').write_text(json.dumps(board));(folder/'mode-plan.json').write_text(json.dumps(plan))
    with pytest.raises(ValueError): load('ev29g58a',2,tmp_path)


@pytest.mark.parametrize('defect',['drop','shrink','binding','fixture'])
def test_saved_queue_cannot_silently_shrink_reviewed_work(defect):
    goal=prepare('ev29g58a','dedicated',revision=2)
    row=next(t for t in goal['tasks'] if t['id']=='instance.CAN1')
    if defect=='drop': row['modes'].pop()
    if defect=='shrink': row['modes'][0]['acceptance']=['read one register']
    if defect=='binding': row['peripheral_binding']['base']=0
    if defect=='fixture': row['fixture_policy']=[]
    with pytest.raises(ValueError,match='Retain every source-reviewed'): validate(goal)


def test_saved_c0_review_cannot_be_relabelled_b0():
    goal=prepare('ev29g58a','dedicated',revision=2)
    goal['silicon_revision']=1
    with pytest.raises(ValueError,match='does not apply'): validate(goal)
