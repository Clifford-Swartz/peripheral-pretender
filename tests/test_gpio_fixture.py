"""Reviewed GPIO facts must prevent a loaded/reserved pull stimulus fixture."""
import hashlib,json
from pathlib import Path
import subprocess,sys

import pytest

from tools.pp.gpio_fixture import eic_pull_plan,select_eic_pull_pin

ROOT=Path(__file__).resolve().parents[1]
HEADER=ROOT/'firmware/hello/boards/pic32cm_jh01_cnano/board.h'


def test_default_route_matches_exact_unloaded_bonded_eic_pin():
    plan=eic_pull_plan('ev29g58a',HEADER,ROOT)
    assert (plan['pad'],plan['group'],plan['pin'],plan['extint'],plan['pmux'])==('PA04',0,4,4,0)
    assert not plan['board_connections'] and plan['expected_line']=='fixture-eic: group=0x0 pin=0x04 extint=0x4'
    assert len(plan['header_sha256'])==64


@pytest.mark.parametrize('pin',['PA16','PA08','PA00','PA19','PA30','PB02','PC00'])
def test_pin_selection_refuses_loaded_reserved_and_unbonded_routes(pin):
    with pytest.raises(ValueError,match='unloaded'):select_eic_pull_pin('ev29g58a',HEADER,ROOT,pin)


def test_upper_bank_selection_is_validated_and_fingerprinted(tmp_path):
    before=HEADER.read_bytes();plan=select_eic_pull_pin('ev29g58a',HEADER,ROOT,'PA10')
    assert plan['extint']==10 and plan['expected_line']=='fixture-eic: group=0x0 pin=0x0A extint=0xA'
    target=tmp_path/'board.h';target.write_bytes(plan['prepared_header'].encode('utf8'))
    assert hashlib.sha256(target.read_bytes()).hexdigest()==plan['header_sha256']
    assert eic_pull_plan('ev29g58a',target,ROOT)['pad']=='PA10'
    assert HEADER.read_bytes()==before


@pytest.mark.parametrize('defect',['loaded','wrong-line','disabled-report','missing-pin','line-range'])
def test_invalid_declared_route_is_rejected_before_hardware(defect,tmp_path):
    text=HEADER.read_text()
    if defect=='loaded':text=text.replace('TEST_PIN            4U','TEST_PIN            16U').replace('TEST_EXTINT         4U','TEST_EXTINT         0U')
    if defect=='wrong-line':text=text.replace('TEST_EXTINT         4U','TEST_EXTINT         0U')
    if defect=='disabled-report':text=text.replace('PP_GPIO_TEST_ROUTE_REPORT 1','PP_GPIO_TEST_ROUTE_REPORT 0')
    if defect=='missing-pin':text=text.replace('#define TEST_PIN            4U','')
    if defect=='line-range':text=text.replace('TEST_EXTINT         4U','TEST_EXTINT         16U')
    target=tmp_path/'board.h';target.write_text(text)
    with pytest.raises(ValueError):eic_pull_plan('ev29g58a',target,ROOT)


def test_pin_override_requires_facts_for_that_board():
    header=ROOT/'firmware/hello/boards/pic32cm_mc00_cpro/board.h'
    assert eic_pull_plan('ev15n46a',header,ROOT) is None
    with pytest.raises(ValueError,match='reviewed'):select_eic_pull_pin('ev15n46a',header,ROOT,'PA04')


def test_factory_prepares_high_bank_and_rejects_loaded_override_without_workspace(tmp_path):
    good=tmp_path/'good';bad=tmp_path/'bad'
    base=[sys.executable,str(ROOT/'scripts/prepare_firmware_peripheral_fixture.py')]
    options=['--board','ev29g58a','--serial','no-hardware','--revision','2']
    result=subprocess.run([*base,str(good),*options,'--gpio-test-pad','PA10'],cwd=ROOT,capture_output=True,text=True,timeout=60)
    assert result.returncode==0,result.stderr
    plan=json.loads((good/'.pp/gpio-test-route.json').read_text())
    assert plan['extint']==10
    assert hashlib.sha256((good/'boards/pic32cm_jh01_cnano/board.h').read_bytes()).hexdigest()==plan['header_sha256']
    for case in ['eic','evsys']:
        recipe=json.loads((good/f'.pp/{case}.firmware-test.json').read_text())
        assert plan['expected_line'] in recipe['serial']['expected_lines']
    result=subprocess.run([*base,str(bad),*options,'--gpio-test-pad','PA16'],cwd=ROOT,capture_output=True,text=True,timeout=60)
    assert result.returncode!=0 and not bad.exists()
