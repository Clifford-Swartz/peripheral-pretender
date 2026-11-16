"""ADC probes bind exact named routes and roles instead of MC00 constants."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import shutil

import pytest

from tools.pp import adc_fixture as af
from tools.pp.gpio_fixture import select_eic_pull_pin

ROOT=Path(__file__).resolve().parents[1]
HEADER=ROOT/'firmware/hello/boards/pic32cm_jh01_cnano/board.h'


def test_exact_adc_event_dma_identity_and_unloaded_pin(tmp_path):
    p=af.adc_sequence_plan('ev29g58a',2,ROOT,HEADER)
    assert p['did_expected']==0x11060202 and p['did_mask']==0xFFFFFFFF
    assert p['gpio']['pad']=='PA04' and p['gpio']['extint']==4
    assert p['events']==dict(eic_input=20,adc0_resrdy=68,adc0_start=28,adc0_sync=29)
    assert p['dma_triggers']==dict(ADC0=42,ADC1=43)
    assert p['clocks']==dict(ADC0=36,ADC1=37,EIC=2,EVSYS1=6)
    assert p['mode_plan']['path']=='tools/pp_web/boards/ev29g58a/mode-plan.json'
    assert p['header_sha256']==hashlib.sha256(HEADER.read_bytes()).hexdigest()
    header=tmp_path/'plan.h';af.write_adc_sequence_header(p,header)
    assert '#define TRIG_ADC0 0x2aU' in header.read_text()
    assert '#define EXTINT_IN 0x4U' in header.read_text()


def test_upper_config_bank_and_named_event_are_derived_together():
    route=select_eic_pull_pin('ev29g58a',HEADER,ROOT,'PA10')
    p=af.adc_sequence_plan('ev29g58a',2,ROOT,HEADER,prepared_text=route['prepared_header'])
    assert p['gpio']['pin']==10 and p['gpio']['extint']==10 and p['events']['eic_input']==26
    assert 'PA10 EXTINT10 EIC26' in p['expected_line']


@pytest.mark.parametrize('revision',[None,1])
def test_other_revisions_do_not_inherit_review(revision):
    with pytest.raises(ValueError,match='exact-revision'):
        af.adc_sequence_plan('ev29g58a',revision,ROOT,HEADER)


@pytest.mark.parametrize('defect',['ip-version','host','client'])
def test_unsupported_ip_or_dual_roles_require_adaptation(monkeypatch,defect):
    review=deepcopy(af.load_modes('ev29g58a',2,ROOT))
    if defect=='ip-version':review['plans']['ADC0']['peripheral_binding']['ip_version']='other'
    else:review['plans']['ADC0' if defect=='host' else 'ADC1']['peripheral_binding']['params']['MASTER_SLAVE_MODE']='0'
    monkeypatch.setattr(af,'load_modes',lambda *a:review)
    with pytest.raises(ValueError):af.adc_sequence_plan('ev29g58a',2,ROOT,HEADER)


@pytest.mark.parametrize('defect',['event','dma','dmac'])
def test_missing_named_binding_never_falls_back_to_arithmetic(tmp_path,defect):
    folder=tmp_path/'tools/pp_web/boards/ev29g58a';folder.mkdir(parents=True)
    for name in ['board.json','mode-plan.json','qualification.json']:shutil.copy2(ROOT/'tools/pp_web/boards/ev29g58a'/name,folder/name)
    device=tmp_path/'devices/pic32cm5164jh01048.json';device.parent.mkdir()
    d=json.loads((ROOT/'devices/pic32cm5164jh01048.json').read_text())
    if defect=='event':d['events']['generators']=[e for e in d['events']['generators'] if e['name']!='ADC0_RESRDY']
    if defect=='dma':next(t for t in d['dmac_triggers'] if t['instance']=='ADC0')['id']=36
    if defect=='dmac':next(i for i in d['instances'] if i['name']=='DMAC')['ip_version']='other'
    device.write_text(json.dumps(d))
    spec=json.loads((folder/'mode-plan.json').read_text());spec['descriptor_sha256']=hashlib.sha256(device.read_bytes()).hexdigest()
    (folder/'mode-plan.json').write_text(json.dumps(spec))
    with pytest.raises(ValueError):af.adc_sequence_plan('ev29g58a',2,tmp_path,HEADER)


def test_timing_clock_must_be_explicitly_reviewed():
    text=HEADER.read_text().replace('48000000U','24000000U')
    with pytest.raises(ValueError,match='48 MHz'):
        af.adc_sequence_plan('ev29g58a',2,ROOT,HEADER,prepared_text=text)
