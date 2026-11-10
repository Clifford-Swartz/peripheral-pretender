"""Coverage fails closed and never promotes sibling-board evidence."""
import json
from pathlib import Path
import pytest
from tools.model_registry import ROOT, coverage, load_registry


def test_all_exact_profiles_registered_and_evidence_resolves():
    data = coverage()
    # coverage() lists every device the store has (devices/*.json); the PIC18
    # generator needs no profile, so profiles/ is not the full set
    assert {m['device'] for m in data['models']} == {p.stem for p in (ROOT/'devices').glob('*.json')}
    assert data['unlisted_features'] == 'unsupported'
    for m in data['models']:
        for f in m['features']:
            assert f['status'] != 'validated'
            for e in f['evidence']:
                assert e['available'], e
                assert len(e['sha256']) == 64


def test_nano_does_not_inherit_pro_silicon_validation():
    data = coverage(board='ev10n93a')
    assert data['board']['hardware_compared'] is False
    assert [m['device'] for m in data['models']] == ['pic32cm1216mc00032']
    assert any('physical hardware' in s for s in data['board']['limitations'])


@pytest.mark.parametrize('kwargs', [dict(device='pic32cm'), dict(board='../profiles'),
    dict(board='ev10n93a', device='pic32cm1216mc00048')])
def test_unknown_or_mismatched_targets_fail(kwargs):
    with pytest.raises(ValueError):
        coverage(**kwargs)


def test_future_schema_and_external_evidence_fail(tmp_path):
    path=tmp_path/'registry.json'
    data=load_registry()
    data['schema_version']=2
    path.write_text(json.dumps(data),encoding='utf-8')
    with pytest.raises(ValueError,match='schema'):load_registry(path)
    data['schema_version']=1
    data['models'][0]['features'][0]['evidence'][0]['path']='../secret'
    path.write_text(json.dumps(data),encoding='utf-8')
    with pytest.raises(ValueError,match='relative'):load_registry(path)


def test_recorded_evidence_cannot_survive_input_drift(tmp_path, monkeypatch):
    import tools.model_registry as registry
    (tmp_path/'models/evidence').mkdir(parents=True)
    data=load_registry()
    (tmp_path/'models/registry.json').write_text(json.dumps(data),encoding='utf-8')
    record={'simulation':'passed','inputs':{'missing-source.c':'0'*64}}
    (tmp_path/'models/evidence/mc00-nano-pwm-rc-adc.json').write_text(json.dumps(record),encoding='utf-8')
    monkeypatch.setattr(registry,'ROOT',tmp_path)
    result=registry.coverage('pic32cm1216mc00032')
    example=result['examples'][0]
    assert example['recorded_run']['simulation']=='stale or missing inputs'
    assert example['recorded_run']['physical_validation']=='pending'
