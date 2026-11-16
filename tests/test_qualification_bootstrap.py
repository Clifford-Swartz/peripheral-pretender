import hashlib,json,zipfile
from pathlib import Path
import pytest
from scripts import bootstrap_qualification_windows as bootstrap

def test_archive_checksum_is_required_before_extraction(tmp_path):
    p=tmp_path/'wrong.zip';p.write_bytes(b'not the pinned upstream archive')
    with pytest.raises(ValueError,match='checksum'):bootstrap.validate_archive(p,tmp_path/'python')
    assert not (tmp_path/'python').exists()

@pytest.mark.parametrize('member',['../escape.py','/escape.py','..\\escape.py','C:/escape.py','python.exe:payload'])
def test_archive_cannot_escape_or_use_windows_stream_paths(tmp_path,monkeypatch,member):
    p=tmp_path/'test.zip'
    with zipfile.ZipFile(p,'w') as z:z.writestr(member,b'test')
    monkeypatch.setattr(bootstrap,'ARCHIVE_SHA256',bootstrap.sha(p))
    with pytest.raises(ValueError,match='escapes'):bootstrap.validate_archive(p,tmp_path/'python')

def test_regular_archive_passes_validation_without_extracting(tmp_path,monkeypatch):
    p=tmp_path/'test.zip'
    with zipfile.ZipFile(p,'w') as z:z.writestr('python.exe',b'test')
    monkeypatch.setattr(bootstrap,'ARCHIVE_SHA256',bootstrap.sha(p))
    bootstrap.validate_archive(p,tmp_path/'python');assert not (tmp_path/'python').exists()

def receipt(tmp_path):
    p=tmp_path/'python';p.mkdir();(p/'python.exe').write_bytes(b'owned test runtime')
    contract={'python':'test','archive_sha256':'verified test container'}
    data=dict(contract=contract,files=bootstrap.manifest(p))
    (p/bootstrap.RECEIPT).write_text(json.dumps(data))
    return p,contract,data

def test_existing_matching_runtime_is_read_only(tmp_path):
    p,c,r=receipt(tmp_path);before=(p/'python.exe').read_bytes()
    assert bootstrap.verify_existing(p,c)==r and (p/'python.exe').read_bytes()==before

@pytest.mark.parametrize('change',['file','extra','contract','missing_receipt'])
def test_foreign_or_changed_runtime_is_never_adopted(tmp_path,change):
    p,c,_=receipt(tmp_path)
    if change=='file':(p/'python.exe').write_bytes(b'changed')
    elif change=='extra':(p/'extra.pth').write_text('extra')
    elif change=='contract':c={'python':'different'}
    else:(p/bootstrap.RECEIPT).unlink()
    before={f.name:f.read_bytes() for f in p.iterdir()}
    with pytest.raises(ValueError):bootstrap.verify_existing(p,c)
    assert {f.name:f.read_bytes() for f in p.iterdir()}==before
