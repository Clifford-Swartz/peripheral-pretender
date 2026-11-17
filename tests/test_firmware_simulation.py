"""Saved-recipe simulator identity, coverage and bounded transcript evidence."""
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

spec = importlib.util.spec_from_file_location("firmware_simulation", Path(__file__).resolve().parents[1] / "vscode/hardware-worker/firmware_simulation.py")
sim = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sim)


def test_native_utf8_request_survives_non_utf8_windows_pipe_locale(tmp_path):
    config=dict(board='ev29g58a',device='PIC32CM5164JH01048',engine='renode',revision=2,
                timeout_ms=1000,required_features=['firmware'])
    planned=sim.plan(config)
    assert planned['runtime'] and any('±' in s for s in planned['coverage']['limitations'])
    elf=tmp_path/'μ-fixture.elf';elf.write_bytes(b'never execute; hash guard must stop this')
    request=dict(action='execute',simulation=planned,elf=str(elf),firmware_sha256='0'*64,serial=dict(completion_line='PP:EXIT 0'))
    # Include enough real-plan metadata to cross the former truncation point.
    request['transport_padding']='\u03bc' * 20000
    payload=json.dumps(request,ensure_ascii=False).encode('utf8')+b'\n'
    assert 32769 < len(payload) <= sim.MAX_REQUEST_BYTES
    child=subprocess.Popen([sys.executable,'-u',str(Path(sim.__file__)),str(Path(__file__).resolve().parents[1])],
        stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
        env={**os.environ,'PYTHONIOENCODING':'cp1252','PYTHONUTF8':'0'})
    try:
        child.stdin.write(payload);child.stdin.flush()  # keep parent-death pipe open
        line=child.stdout.readline();child.wait(timeout=30)
        assert json.loads(line)==dict(error='ELF snapshot changed before simulation')
        assert child.returncode==1
    finally:
        if child.poll() is None:child.kill();child.wait(timeout=10)
        child.stdin.close();child.stdout.close();child.stderr.close()


def test_bounded_request_framing_preserves_unicode_and_parent_death_pipe():
    value={'name':'\u03bc'*20000}
    raw=json.dumps(value,ensure_ascii=False).encode('utf8')+b'\n'
    pipe=io.BytesIO(raw+b'parent-death sentinel')
    assert sim.read_request(pipe)==value
    assert pipe.read()==b'parent-death sentinel'  # consume only the first frame
    exact=b'{"padding":"'+b'x'*(sim.MAX_REQUEST_BYTES-len(b'{"padding":""}\n'))+b'"}\n'
    assert len(exact)==sim.MAX_REQUEST_BYTES
    assert len(sim.read_request(io.BytesIO(exact))['padding'])>32768
    for invalid in [b'',b'{}',b'\xff\n',b'{broken}\n',exact[:-1]+b'x\n']:
        with pytest.raises((ValueError,UnicodeDecodeError)):
            sim.read_request(io.BytesIO(invalid))


def test_catalog_requires_exact_device_and_marks_unsupported_and_unreviewed(tmp_path, monkeypatch):
    import tools.pp.qemu
    binary = tmp_path / "qemu"
    binary.write_bytes(b"test runtime; never executed")
    monkeypatch.setattr(tools.pp.qemu, "find_qemu", lambda **kw: binary)
    config = dict(board="ev66e56a", device="AVR64EA48", engine="qemu", timeout_ms=1000,
                  required_features=["firmware", "analog-cosimulation", "adc-special-mode"])
    p = sim.plan(config)
    assert p["machine"] == "avr64ea48-cnano" and p["runtime"]["sha256"] == sim.sha(binary)
    assert [(g["id"], g["status"]) for g in p["coverage"]["gaps"]] == [("analog-cosimulation", "unsupported"), ("adc-special-mode", "unreviewed")]
    with pytest.raises(ValueError, match="does not match"):
        sim.plan({**config, "device": "PIC16F18446"})
    with pytest.raises(ValueError, match="Unknown simulation board"):
        sim.plan({**config, "board": "made-up"})


def test_unavailable_runtime_is_a_coverage_gap(monkeypatch):
    import tools.pp.qemu
    def missing(**kw):
        raise tools.pp.qemu.QemuNotFound("runtime missing")
    monkeypatch.setattr(tools.pp.qemu, "find_qemu", missing)
    p = sim.plan(dict(board="ev66e56a", device="avr64ea48", engine="qemu", timeout_ms=1000))
    assert p["runtime"] is None and p["coverage"]["gaps"][0]["kind"] == "runtime_unavailable"


def test_renode_revision_is_resolved_and_checked_for_the_exact_part(tmp_path, monkeypatch):
    import tools.pp_renode.run
    # Planning lazily imports assembly, which binds find_renode at import.
    # Load it before installing the fake binary so later real-runtime tests
    # cannot retain this test's stub through that module-level binding.
    import tools.pp_renode.assembly
    binary = tmp_path / "renode"
    binary.write_bytes(b"test runtime; never executed")
    monkeypatch.setattr(tools.pp_renode.run, "find_renode", lambda: binary)
    config = dict(board="ev29g58a", device="PIC32CM5164JH01048", engine="renode", timeout_ms=1000)
    assert sim.plan(config)["revision"] == 1  # existing B0 default remains explicit
    assert sim.plan({**config, "revision": 2})["revision"] == 2
    for invalid in [0, True, -1, 16, 1.5]:
        with pytest.raises(ValueError, match="declared silicon revision"):
            sim.plan({**config, "revision": invalid})
    with pytest.raises(ValueError, match="requires Renode"):
        sim.plan({**config, "engine": "qemu", "revision": 2})


def test_resolved_revision_reaches_the_runner(tmp_path, monkeypatch):
    import tools.pp
    req = request(tmp_path, monkeypatch)
    req["simulation"].update(engine="renode", revision=2)
    def run(options):
        assert options.revision == 2
        options.on_uart(b"PASS\nPP:EXIT 00\n")
        return SimpleNamespace(status="exit", to_dict=lambda: {"unimplemented_summary": {"counts": {}}, "diagnostics": {"available": True}})
    monkeypatch.setattr(tools.pp, "run", run)
    assert sim.execute(req)["coverage"]["gaps"] == []


def test_explicit_larger_simulator_capture_preserves_exact_raw_evidence(tmp_path,monkeypatch):
    import base64,hashlib,tools.pp
    req=request(tmp_path,monkeypatch);req['serial']['max_bytes']=131072
    raw=b'\xff'+b'x'*80000+b'\nPASS\nPP:EXIT 00\n'
    def run(options):
        for start in range(0,len(raw),4096):options.on_uart(raw[start:start+4096])
        return SimpleNamespace(status='exit',to_dict=lambda:{'unimplemented_summary':{'counts':{}}})
    monkeypatch.setattr(tools.pp,'run',run)
    result=sim.execute(req)['serial']
    assert result['reason']=='complete' and result['bytes']==len(raw)
    assert base64.b64decode(result['raw_base64'])==raw and result['raw_sha256']==hashlib.sha256(raw).hexdigest()
    req['serial']['max_bytes']=65536
    result=sim.execute(req)['serial'];assert result['reason']=='output_limit' and result['bytes']==65536


@pytest.mark.parametrize('bound',[None,True,0,1023,262145,'131072',1.5])
def test_invalid_simulator_capture_bound_is_refused_before_the_runner(tmp_path,monkeypatch,bound):
    import tools.pp
    req=request(tmp_path,monkeypatch);req['serial']['max_bytes']=bound
    def forbidden(*args):raise AssertionError('Invalid capture must not start a runner')
    monkeypatch.setattr(tools.pp,'run',forbidden)
    with pytest.raises(ValueError,match='max_bytes'):sim.execute(req)


def test_explicit_execution_is_normalized_and_bound_to_the_runtime():
    config=dict(board='ev29g58a',device='PIC32CM5164JH01048',engine='renode',timeout_ms=1000,
                execution=dict(max_block_size=1,mips=48))
    result=sim.plan(config)
    assert result['execution']==dict(mips=48,max_block_size=1)
    if result['runtime']:
        assert result['runtime']['execution']==result['execution']
    for execution in [None,{},dict(mips=48),dict(mips=True,max_block_size=1),dict(mips=48,max_block_size=1,extra=True)]:
        with pytest.raises(ValueError):sim.plan({**config,'execution':execution})
    with pytest.raises(ValueError,match='require Renode'):
        sim.plan({**config,'engine':'qemu'})


def test_execution_reaches_the_runner_and_requires_both_runtime_receipts(tmp_path,monkeypatch):
    import tools.pp
    req=request(tmp_path,monkeypatch);execution=dict(mips=48,max_block_size=1)
    req['simulation'].update(engine='renode',execution=execution)
    receipt=dict(verified=True,before=execution.copy(),after=execution.copy())
    def run(options):
        assert (options.mips,options.max_block_size)==(48,1)
        options.on_uart(b'PASS\nPP:EXIT 00\n')
        return SimpleNamespace(status='exit',to_dict=lambda:dict(unimplemented_summary={'counts':{}},diagnostics={'available':True},execution=receipt))
    monkeypatch.setattr(tools.pp,'run',run)
    assert sim.execute(req)['runner']['execution']['verified']
    receipt['after']={**execution,'max_block_size':2}
    with pytest.raises(ValueError,match='attest'):sim.execute(req)
    receipt['after']=execution.copy();receipt['verified']=False
    with pytest.raises(ValueError,match='attest'):sim.execute(req)


def test_nvm_scenarios_are_scoped_and_maximum_is_a_coverage_gap():
    config=dict(board='ev29g58a',device='PIC32CM5164JH01048',engine='renode',revision=2,timeout_ms=1000)
    assert 'nvm_timing' not in sim.plan(config)
    selected=sim.plan({**config,'nvm_timing_profile':'published-max'})
    assert selected['nvm_timing']['commands_ns']['eraseTimeNs']==10500000
    assert any(g['kind']=='simulation_scenario' for g in selected['coverage']['gaps'])
    assert not any(g['kind']=='simulation_scenario' for g in sim.plan({**config,'nvm_timing_profile':'observed-nominal'})['coverage']['gaps'])
    for change in [dict(revision=1),dict(engine='qemu',revision=None),dict(nvm_timing_profile='custom'),dict(nvm_timing_profile=None)]:
        with pytest.raises(ValueError):sim.plan({**config,'nvm_timing_profile':'published-max',**change})


def test_old_nvm_contract_cannot_silently_reuse_a_current_approval(tmp_path):
    from tools.pp_renode.nvm_timing import profile
    planned=sim.plan(dict(board='ev29g58a',device='PIC32CM5164JH01048',engine='renode',revision=2,timeout_ms=1000,nvm_timing_profile='observed-nominal'))
    assert planned['nvm_timing']['contract']=='pp-nvm-timing-v2'
    planned['nvm_timing']=profile('observed-nominal','pic32cm5164jh01048',2,contract='pp-nvm-timing-v1')
    with pytest.raises(ValueError,match='firmware_plan again'):
        sim.execute(dict(simulation=planned,elf=str(tmp_path/'never-opened.elf'),firmware_sha256='0'*64))


def test_nvm_scenario_reaches_runner_and_requires_matching_configuration(tmp_path,monkeypatch):
    import tools.pp
    from tools.pp_renode.nvm_timing import profile
    req=request(tmp_path,monkeypatch);selected=profile('published-max','pic32cm5164jh01048',2)
    req['simulation'].update(engine='renode',revision=2,nvm_timing_profile='published-max',nvm_timing=selected)
    receipt=dict(configuration_verified=True,profile=selected,platform_sha256='a'*64)
    def run(options):
        assert options.nvm_timing_profile=='published-max'
        options.on_uart(b'PASS\nPP:EXIT 00\n')
        return SimpleNamespace(status='exit',to_dict=lambda:dict(unimplemented_summary={'counts':{}},diagnostics={'available':True},nvm_timing=receipt))
    monkeypatch.setattr(tools.pp,'run',run)
    assert sim.execute(req)['runner']['nvm_timing']['profile']==selected
    receipt['configuration_verified']=False
    with pytest.raises(ValueError,match='NVM timing'):sim.execute(req)
    receipt['configuration_verified']=True;receipt['profile']={**selected,'id':'observed-nominal'}
    with pytest.raises(ValueError,match='NVM timing'):sim.execute(req)
    receipt['profile']=selected;receipt['platform_sha256']='missing'
    with pytest.raises(ValueError,match='NVM timing'):sim.execute(req)


@pytest.mark.parametrize("raw,config,reason", [
    (b"PASS\r\nPP:EXIT 00\r\n", {}, "complete"),
    (b"PP:EXIT 1\nSTART\nPASS\nPP:EXIT 00\n", {"start_line": "START"}, "firmware_exit"),
    (b"PASS\nPP:EXIT 00", {}, "timeout"),
    (b"PASS\nPP:EXIT 00\n", {"start_line": "START"}, "timeout"),
    (b"PASS\nPP:EXIT 00\n", {}, "output_limit"),
])
def test_complete_lines_framing_and_failure_precedence(raw, config, reason):
    result = sim.transcript(raw, {"completion_line": "PP:EXIT 00", **config}, "output_limit" if reason == "output_limit" else "timeout", 1)
    assert result["reason"] == reason
    assert result["raw_sha256"] and result["bytes"] == len(raw)


def request(tmp_path, monkeypatch):
    binary, elf = tmp_path / "runtime", tmp_path / "firmware.elf"
    binary.write_bytes(b"runtime")
    elf.write_bytes(b"firmware")
    p = dict(board="ev66e56a", device="avr64ea48", engine="qemu", machine="avr64ea48-cnano", timeout_ms=1000,
             required_features=[], runtime={"binary": str(binary), "sha256": sim.sha(binary)}, coverage={"gaps": []})
    monkeypatch.setattr(sim, "plan", lambda _: p)
    return dict(simulation=p, elf=str(elf), firmware_sha256=sim.sha(elf), serial={"completion_line": "PP:EXIT 00"})


def test_saved_uart_stimulus_reaches_the_runner_with_canonical_bytes(tmp_path, monkeypatch):
    import base64,hashlib,tools.pp
    req=request(tmp_path,monkeypatch);req['simulation']['engine']='renode'
    payload=b'0123456789abcdef0123456789abcdef\n'
    req['uart_stimulus']=dict(base64=base64.b64encode(payload).decode(),delay_ms=10)
    receipt=dict(bytes=len(payload),sha256=hashlib.sha256(payload).hexdigest(),delay_s=.01,transport='Renode console WriteChar queue')
    def run(options):
        assert options.uart_input==payload and options.uart_input_delay_s==.01
        options.on_uart(b'PASS\nPP:EXIT 00\n')
        return SimpleNamespace(status='exit',to_dict=lambda:dict(unimplemented_summary={'counts':{}},diagnostics={'available':True},uart_stimulus=receipt))
    monkeypatch.setattr(tools.pp,'run',run)
    assert sim.execute(req)['runner']['uart_stimulus']==receipt


@pytest.mark.parametrize('stimulus',[
    None,{},[],dict(base64='eA==',delay_ms=True),dict(base64='eA==',delay_ms=0),
    dict(base64='eA==',delay_ms=1001),dict(base64='',delay_ms=1),
    dict(base64='eA=!',delay_ms=1),dict(base64='eB==',delay_ms=1),
    dict(base64='eA==',delay_ms=1,extra=True),dict(base64='eA=='*400,delay_ms=1),
])
def test_invalid_saved_stimulus_cannot_launch_a_simulator(tmp_path,monkeypatch,stimulus):
    import tools.pp
    req=request(tmp_path,monkeypatch);req['simulation']['engine']='renode';req['uart_stimulus']=stimulus
    monkeypatch.setattr(tools.pp,'run',lambda _:pytest.fail('Invalid stimulus must be refused before simulator launch'))
    with pytest.raises(ValueError):sim.execute(req)


def test_saved_monitor_input_does_not_silently_select_a_different_qemu_transport(tmp_path,monkeypatch):
    import tools.pp
    req=request(tmp_path,monkeypatch);req['uart_stimulus']=dict(base64='eA==',delay_ms=1)
    monkeypatch.setattr(tools.pp,'run',lambda _:pytest.fail('No implicit transport fallback'))
    with pytest.raises(ValueError,match='requires Renode'):sim.execute(req)


def test_runtime_access_gaps_do_not_become_clean_coverage(tmp_path, monkeypatch):
    import tools.pp
    req = request(tmp_path, monkeypatch)
    def run(options):
        options.on_uart(b"PASS\nPP:EXIT 00\n")
        return SimpleNamespace(status="exit", to_dict=lambda: {"uart": "unused", "unimplemented_summary": {"counts": {"unimp": 3, "guest_error": 1}}})
    monkeypatch.setattr(tools.pp, "run", run)
    result = sim.execute(req)
    assert result["serial"]["reason"] == "complete"
    assert [g["kind"] for g in result["coverage"]["gaps"]] == ["observed_unimplemented", "guest_errors"]


def test_output_is_bounded_and_changed_elf_is_refused(tmp_path, monkeypatch):
    import tools.pp
    req = request(tmp_path, monkeypatch)
    def run(options):
        options.on_uart(b"x" * 100000)
    monkeypatch.setattr(tools.pp, "run", run)
    r = sim.execute(req)
    assert r["serial"]["reason"] == "output_limit" and r["serial"]["bytes"] == 65536
    Path(req["elf"]).write_bytes(b"changed")
    with pytest.raises(ValueError, match="ELF snapshot changed"):
        sim.execute(req)
