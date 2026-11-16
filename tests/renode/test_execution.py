"""Execution settings must be explicit, bounded and read back from Renode."""
import pytest
from tools.pp_renode.execution import observe, profile, settings


@pytest.mark.parametrize("value", [0,10001,True,48.5,"48"])
def test_invalid_mips_is_not_coerced(value):
    with pytest.raises(ValueError,match="mips"):
        settings(mips=value)


@pytest.mark.parametrize("value", [0,2048,False,1.5])
def test_invalid_block_size_is_not_coerced(value):
    with pytest.raises(ValueError,match="max_block_size"):
        settings(max_block_size=value)


def test_saved_profiles_cannot_depend_on_unspecified_or_unknown_settings():
    for value in [None,[],{},dict(mips=48),dict(mips=48,max_block_size=None),dict(mips=48,max_block_size=1,extra=True)]:
        with pytest.raises(ValueError,match="execution"):
            profile(value)


def test_receipt_reads_actual_properties_and_rejects_clamping_or_missing_properties():
    class Host:
        def __init__(self,mips="0x30",block="0x1"):
            self.values={"cpu PerformanceInMips":mips,"cpu MaximumBlockSize":block}
        def execute(self,command):return self.values[command]
    requested=profile(dict(max_block_size=1,mips=48))
    assert observe(Host(),requested)==requested
    with pytest.raises(ValueError,match="differs"):
        observe(Host(mips="0x64"),requested)
    with pytest.raises(ValueError,match="Cannot attest"):
        observe(Host(block="No such property"),requested)


@pytest.mark.parametrize("failure", ["clamped", "changed"])
def test_unaccepted_or_changed_settings_fail_before_a_verified_result(tmp_path,monkeypatch,failure):
    import importlib
    from types import SimpleNamespace
    module=importlib.import_module('tools.pp_renode.run')
    repl=tmp_path/'board.repl';repl.write_text('')
    monkeypatch.setattr(module,'generate',lambda *a,**k:SimpleNamespace(console='uart0',port='port',repl=repl,setup=[],load=lambda elf:[]))
    class Host:
        def __init__(self):self.values={'PerformanceInMips':100,'MaximumBlockSize':2047};self.ran=False;self.ended=False
        def begin(self,path):path.write_text('')
        def end(self):self.ended=True
        def execute(self,command,*args):
            if command.startswith('cpu '):
                words=command.split()
                if len(words)==3:
                    if failure!='clamped':self.values[words[1]]=int(words[2])
                    return ''
                return hex(self.values[words[1]])
            if command.startswith('emulation RunFor'):
                self.ran=True;self.values['MaximumBlockSize']=2
            return ''
    host=Host()
    with pytest.raises(ValueError,match='differs'):
        module._run_shared(host,tmp_path/'fw.elf','test',0.001,2,mips=48,max_block_size=1,requested_execution=dict(mips=48,max_block_size=1))
    assert host.ended
    assert host.ran==(failure=='changed')
