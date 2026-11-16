import io,ssl,zipfile
from pathlib import Path
import pytest
from scripts import fetch_packs as fetch

def test_certificate_verification_is_enabled():
    context=fetch.download_context()
    assert context.check_hostname and context.verify_mode==ssl.CERT_REQUIRED

def test_selected_pack_names_use_pinned_entries_only(tmp_path,monkeypatch):
    called=[];monkeypatch.setattr(fetch,'fetch',lambda p,root,force:called.append((p['path'],root,force)))
    assert fetch.main(['--packs-dir',str(tmp_path),'--pack','PIC32CM-JH_DFP','--pack','CMSIS'])==0
    assert {p[0][1] for p in called}=={'PIC32CM-JH_DFP','CMSIS'} and all(p[1]==tmp_path and not p[2] for p in called)
    called.clear();fetch.main(['--packs-dir',str(tmp_path)]);assert len(called)==len(fetch.PACKS)

def test_unknown_pack_does_not_start_download(tmp_path,monkeypatch):
    called=[];monkeypatch.setattr(fetch,'fetch',lambda *args:called.append(args))
    with pytest.raises(SystemExit):fetch.main(['--packs-dir',str(tmp_path),'--pack','unknown'])
    assert not called

@pytest.mark.parametrize('name',['../outside.h','/outside.h','..\\outside.h','C:/outside.h','file:stream'])
def test_pack_archive_paths_cannot_escape(tmp_path,name):
    data=io.BytesIO()
    with zipfile.ZipFile(data,'w') as z:z.writestr(name,b'test')
    data.seek(0)
    with zipfile.ZipFile(data) as z:
        with pytest.raises(ValueError,match='escapes'):fetch.validate_members(z,tmp_path/'pack')

def test_pack_archive_normal_nested_headers_are_allowed(tmp_path):
    data=io.BytesIO()
    with zipfile.ZipFile(data,'w') as z:z.writestr('include/component/tc.h',b'test')
    data.seek(0)
    with zipfile.ZipFile(data) as z:fetch.validate_members(z,tmp_path/'pack')
