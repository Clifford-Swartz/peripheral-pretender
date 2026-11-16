"""Routes must come from exact reviewed board constraints, including VCOM."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import shutil

import pytest

from tools.pp import serial_fixture as sf

ROOT=Path(__file__).resolve().parents[1]


def test_all_routes_bind_unloaded_gpio_or_the_explicit_vcom_exception(tmp_path):
    plan=sf.spi_loopback_plan('ev29g58a',2,ROOT)
    facts=json.loads((ROOT/'tools/pp_web/boards/ev29g58a/qualification.json').read_text())
    free=set(facts['unloaded_edge_gpio_candidates'])
    assert len(plan['routes'])==6 and plan['did_expected']==0x11060202 and plan['did_mask']==0xFFFFFFFF
    for route in plan['routes']:
        if route['vcom_repurpose']:
            assert route['instance']=='SERCOM1' and not route['clock_muxed']
            assert (route['data']['pad'],route['clock']['pad'])==('PA00','PA01')
        else:
            assert route['clock_muxed'] and {route['data']['pad'],route['clock']['pad']}<=free
        assert route['base']==0x42000400+route['number']*0x400
    header=tmp_path/'plan.h';sf.write_spi_loopback_header(plan,header)
    assert '#define PP_SPI_PLAN_DID 0x11060202U' in header.read_text()


@pytest.mark.parametrize('revision',[None,1])
def test_unknown_and_other_revisions_are_not_relabelled(revision):
    with pytest.raises(ValueError,match='exact-revision'):sf.spi_loopback_plan('ev29g58a',revision,ROOT)


@pytest.mark.parametrize('defect',['missing','swap','drive-rx','no-restore','swd'])
def test_vcom_fallback_requires_reviewed_safe_roles(monkeypatch,defect):
    actual=sf.load_modes
    review=deepcopy(actual('ev29g58a',2,ROOT))
    policy=review['spec']['fixture_routes']['spi_pad_loopback']
    route=policy['vcom_repurpose']
    if defect=='missing':policy.pop('vcom_repurpose')
    if defect=='swap':route['tx_pad'],route['rx_pad']=route['rx_pad'],route['tx_pad']
    if defect=='drive-rx':route['clock_muxed']=True
    if defect=='no-restore':route['ram_log_restore_uart']=False
    if defect=='swd':route['tx_pad']='PA30'
    monkeypatch.setattr(sf,'load_modes',lambda *args:review)
    with pytest.raises(ValueError):sf.spi_loopback_plan('ev29g58a',2,ROOT)


def test_other_board_never_inherits_nano_routes():
    with pytest.raises(ValueError,match='wiring facts'):sf.spi_loopback_plan('ev15n46a',2,ROOT)


def test_reviewed_but_incompatible_clock_layout_needs_probe_adaptation(tmp_path):
    folder=tmp_path/'tools/pp_web/boards/ev29g58a';folder.mkdir(parents=True)
    for name in ['board.json','qualification.json','mode-plan.json']:
        shutil.copy2(ROOT/'tools/pp_web/boards/ev29g58a'/name,folder/name)
    device=tmp_path/'devices/pic32cm5164jh01048.json';device.parent.mkdir()
    d=json.loads((ROOT/'devices/pic32cm5164jh01048.json').read_text())
    mclk=next(i for i in d['instances'] if i['name']=='MCLK')
    register=next(r for r in d['ips'][mclk['ip']]['views'][0]['registers'] if r['name']=='APBCMASK')
    next(f for f in register['fields'] if f['name']=='SERCOM1_')['mask']=0x100
    device.write_text(json.dumps(d))
    spec=json.loads((folder/'mode-plan.json').read_text())
    spec['descriptor_sha256']=hashlib.sha256(device.read_bytes()).hexdigest()
    (folder/'mode-plan.json').write_text(json.dumps(spec))
    with pytest.raises(ValueError,match='APBC clock layout'):sf.spi_loopback_plan('ev29g58a',2,tmp_path)
