"""Exact-device probes refuse missing review or a partial DSU identity."""
import hashlib
import json
from pathlib import Path
import shutil

import pytest

from tools.pp.identity_fixture import dsu_identity_plan,write_dsu_identity_header

ROOT=Path(__file__).resolve().parents[1]


def test_guard_binds_exact_descriptor_revision_and_resolvable_source(tmp_path):
    p=dsu_identity_plan('ev29g58a',2,ROOT)
    assert p['did_expected']==0x11060202 and p['did_mask']==0xFFFFFFFF
    assert p['device']=='pic32cm5164jh01048' and p['revision']==2
    source=ROOT/p['mode_plan']['path']
    assert hashlib.sha256(source.read_bytes()).hexdigest()==p['mode_plan']['sha256']
    target=tmp_path/'plan.h';write_dsu_identity_header(p,target)
    assert '#define PP_DEVICE_PLAN_DID 0x11060202U' in target.read_text()


@pytest.mark.parametrize('revision',[None,1,True])
def test_other_unknown_or_boolean_revision_never_inherits_review(revision):
    with pytest.raises(ValueError,match='exact-revision'):dsu_identity_plan('ev29g58a',revision,ROOT)


def test_unreviewed_board_never_inherits_identity():
    with pytest.raises(ValueError,match='exact-revision'):dsu_identity_plan('ev15n46a',2,ROOT)


@pytest.mark.parametrize('mask',[0,0xFF,0xFFFFFFFF])
def test_partial_or_revision_including_masks_are_refused(tmp_path,mask):
    folder=tmp_path/'tools/pp_web/boards/ev29g58a';folder.mkdir(parents=True)
    for name in ['board.json','mode-plan.json']:shutil.copy2(ROOT/'tools/pp_web/boards/ev29g58a'/name,folder/name)
    device=tmp_path/'devices/pic32cm5164jh01048.json';device.parent.mkdir()
    d=json.loads((ROOT/'devices/pic32cm5164jh01048.json').read_text());d['core']['dsu_did_mask']=mask
    device.write_text(json.dumps(d))
    spec=json.loads((folder/'mode-plan.json').read_text());spec['descriptor_sha256']=hashlib.sha256(device.read_bytes()).hexdigest()
    (folder/'mode-plan.json').write_text(json.dumps(spec))
    with pytest.raises(ValueError,match='DID signature/mask'):dsu_identity_plan('ev29g58a',2,tmp_path)
