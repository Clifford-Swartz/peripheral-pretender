from pathlib import Path
import hashlib,importlib.util
import pytest
from tools.pp_renode.native_contract import artifact,uses_armv6m,LIBRARY,CONTRACT

@pytest.mark.parametrize('device,revision,expected',[
 ('pic32cm5164jh01048',2,True),('PIC32CM5164JH01048',2,True),
 ('pic32cm5164jh01048',None,False),('pic32cm5164jh01048',1,False),
 ('pic32cm5164jh01048',True,False),('pic32cm1216mc00048',2,False),
 ('pic32cm5164jh01100',2,False)])
def test_exact_device_revision_selection(device,revision,expected):
 assert uses_armv6m(device,revision) is expected

def test_missing_core_has_no_silent_fallback(tmp_path):
 (tmp_path/'translate-pp-armv6m-le.so').write_bytes(b'retained v1; never execute')
 with pytest.raises(FileNotFoundError,match='native contract'):artifact(tmp_path/'renode.exe','pic32cm5164jh01048',2)
 assert artifact(tmp_path/'renode.exe','pic32cm1216mc00048',None) is None


def test_version_two_identity_is_explicit(tmp_path):
 core=tmp_path/LIBRARY;core.write_bytes(b'v2 test identity; never execute')
 native=artifact(tmp_path/'renode.exe','pic32cm5164jh01048',2)
 assert native['contract']==CONTRACT==2 and native['architecture']=='pp-armv6m-v2'

def test_missing_native_core_is_an_unavailable_runtime(tmp_path,monkeypatch):
 import tools.pp_renode.run as runner
 import tools.pp_renode.assembly
 root=Path(__file__).resolve().parents[1]
 spec=importlib.util.spec_from_file_location('missing_native_simulation',root/'vscode/hardware-worker/firmware_simulation.py');sim=importlib.util.module_from_spec(spec);spec.loader.exec_module(sim)
 binary=tmp_path/'renode.exe';binary.write_bytes(b'never execute')
 monkeypatch.setattr(runner,'find_renode',lambda:binary)
 planned=sim.plan(dict(board='ev29g58a',device='PIC32CM5164JH01048',engine='renode',revision=2,timeout_ms=1000))
 assert planned['runtime'] is None
 assert any(g['kind']=='runtime_unavailable' and 'native contract' in g['detail'] for g in planned['coverage']['gaps'])

def test_native_change_invalidates_an_existing_firmware_plan(tmp_path,monkeypatch):
 import tools.pp_renode.run as runner
 import tools.pp_renode.assembly  # Bind its real runtime before the local stub.
 # Use the direct worker API without starting a native backend or simulator.
 root=Path(__file__).resolve().parents[1]
 spec=importlib.util.spec_from_file_location('native_firmware_simulation',root/'vscode/hardware-worker/firmware_simulation.py');sim=importlib.util.module_from_spec(spec);spec.loader.exec_module(sim)
 binary=tmp_path/'renode.exe';binary.write_bytes(b'never execute')
 core=tmp_path/LIBRARY;core.write_bytes(b'core before')
 monkeypatch.setattr(runner,'find_renode',lambda:binary)
 config=dict(board='ev29g58a',device='PIC32CM5164JH01048',engine='renode',revision=2,timeout_ms=1000)
 planned=sim.plan(config);native=planned['runtime']['native_core'];assert native['path']==str(core)
 assert native['sha256']==hashlib.sha256(b'core before').hexdigest()
 core.write_bytes(b'core after')
 assert sim.plan(config)!=planned
 # The guard fires before opening the nonexistent ELF, so no execution can occur.
 with pytest.raises(ValueError,match='run firmware_plan again'):
  sim.execute(dict(simulation=planned,elf=str(tmp_path/'not-opened.elf'),firmware_sha256='0'*64))
