"""Build and run peripheral contracts through both SDK/device variants."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import pytest
from tools.pp import RunOptions, run

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("board,qualified", [("ev29g58a", True), ("ev15n46a", False), ("ev81x90a", False)])
def test_measured_jh01_rules_do_not_leak_to_other_parts(tmp_path, board, qualified):
    from tools.pp_renode.platform import generate
    platform = generate(board, tmp_path, revision=2 if qualified else None)
    text = platform.repl.read_text(encoding="utf8")
    assert ("localEnableProtection: true" in text) is qualified
    assert ("IRQControllers.PP_Jh01C0Nvic" in text) is qualified
    assert ("CPU.PP_ArmV6M" in text) is qualified
    assert ("observedEventInputs: true" in text) is qualified
    assert ("observedPacAccess: true" in text) is qualified
    assert ("bufferCommandWait: true" in text) is qualified
    assert ("ecc: true" in text) is qualified
    assert ("captureFlagOnInjection: false" in text) is qualified
    assert ("dataCounterGatedSerr: true" in text) is qualified
    assert ("mainCounterGatedSerr: true" in text) is qualified
    assert ("preserveDebugOnSoftwareReset: true" in text) is qualified
    assert ("dataEmptyWriteTimeNs: 18750" in text) is qualified
    assert ("observedC0: true" in text) is qualified
    assert ("observedGpSharing: true" in text) is qualified
    assert ("observedC0Access: true" in text) is qualified
    assert ("Miscellaneous.PP_Mcramc" in text) is qualified
    assert ("PP_DivasIOBus" in text) is qualified
    assert any('RecordSystemResetRequest' in c for c in platform.setup) is qualified
    if qualified:
        assert text.count("bufferCommandWait: true") == 1  # measured TCC0 only
        assert text.count("preserveDebugOnSoftwareReset: true") == 8
        assert f"sysbus.{platform.port} Drive 8 1" in platform.setup
        assert f"sysbus.{platform.port} Drive 9 1" in platform.setup


@pytest.mark.parametrize("board,target,machine", [
    ("ev29g58a", "pic32cm_jh01_cnano", "pic32cm-jh01-cnano"),
    ("ev15n46a", "pic32cm_mc00_cpro", "pic32cm-mc00-cpro"),
])
@pytest.mark.parametrize("app", ["adc", "dmac", "rtc", "ccl", "tccsync", "tcc", "nvmctrl"])
def test_peripheral_contract_on_both_device_variants(board, target, machine, app):
    check_contract(board, target, machine, app, revision=2 if board=="ev29g58a" else None)


@pytest.mark.parametrize('revision',[None,1])
def test_rtc_gp_override_does_not_apply_to_unknown_or_b0_revision(tmp_path,revision):
    from tools.pp_renode.platform import generate
    platform=generate('ev29g58a',tmp_path,revision=revision)
    assert 'observedGpSharing: true' not in platform.repl.read_text()
    assert 'observedC0Access: true' not in platform.repl.read_text()
    assert 'IRQControllers.PP_Jh01C0Nvic' not in platform.repl.read_text()
    assert 'CPU.PP_ArmV6M' not in platform.repl.read_text()
    assert 'observedEventInputs: true' not in platform.repl.read_text()
    assert 'observedPacAccess: true' not in platform.repl.read_text()
    assert 'Miscellaneous.PP_Mcramc' not in platform.repl.read_text()
    table=next(p for p in platform.tables if p.name=='rtc.txt')
    gp=[line.split() for line in table.read_text().splitlines() if line.startswith('reg GP ')]
    assert len(gp)==3 and all(int(row[14],0)&0x60==0 for row in gp)


def test_c0_rtc_gp_register_hooks_and_source_scope(tmp_path):
    from tools.pp_renode.platform import generate
    platform=generate('ev29g58a',tmp_path,revision=2)
    assert platform.repl.read_text().count('observedGpSharing: true')==1
    table=next(p for p in platform.tables if p.name=='rtc.txt')
    rows=[line.split() for line in table.read_text().splitlines() if line.startswith(('reg GP ','reg COMP0 ','reg COMP ','reg ALARM0 '))]
    assert len(rows)==6 and all(int(row[14],0)&0x60==0x60 for row in rows)


def test_c0_dsu_mailbox_hooks_and_hotplug_default_are_scoped(tmp_path):
    import json
    from tools import store
    from tools.pp_renode.platform import generate
    for board,revision,qualified in [('ev29g58a',2,True),('ev29g58a',1,False),('ev15n46a',None,False),('ev81x90a',None,False)]:
        platform=generate(board,tmp_path/(board+str(revision)),revision=revision)
        table=next(p for p in platform.tables if p.name=='dsu.txt')
        rows=[s.split() for s in table.read_text().splitlines() if s.startswith('reg DCC ')]
        assert rows and all(bool(int(r[14],0)&0x60)==qualified for r in rows)
        status=next(s.split() for s in table.read_text().splitlines() if s.startswith('reg STATUSB '))
        catalog=json.loads((store.board(board)/'board.json').read_text())
        descriptor=json.loads(store.path('devices/'+catalog['device']+'.json').read_text())
        ip=next(i['ip'] for i in descriptor['instances'] if i['name']=='DSU')
        original=next(r['reset'] for r in descriptor['ips'][ip]['views'][0]['registers'] if r['name']=='STATUSB')
        assert int(status[7],0)==(original | 0x10 if qualified else original)


def test_jh01_pro_rtc_keeps_legacy_behavior():
    check_contract('ev81x90a','pic32cm_jh01_cpro','pic32cm-jh01-cpro','rtc')


@pytest.mark.parametrize("app", ["nvmecc", "nvmprofile", "divas", "boardboot"])
def test_ecc_and_timing_contracts_on_the_observed_c0_revision(app):
    check_contract("ev29g58a", "pic32cm_jh01_cnano", "pic32cm-jh01-cnano", app, revision=2)


def test_legacy_divas_arithmetic_is_unchanged(tmp_path):
    from tools.pp_renode.host import Host, MONITOR_ERROR
    from tools.pp_renode.platform import generate
    from tools.pp_renode.run import find_renode, RenodeNotFound, _monitor_path
    try:
        find_renode()
    except RenodeNotFound as exc:
        pytest.skip(str(exc))
    platform = generate("ev15n46a", tmp_path/"platform")
    host = Host()
    try:
        host.begin(tmp_path/"legacy-divas.log")
        def command(text):
            said = host.execute(text)
            assert MONITOR_ERROR not in said, said
            return said
        command('mach create "legacy-divas"')
        command('machine LoadPlatformDescription @'+_monitor_path(platform.repl))
        command('sysbus WriteDoubleWord 0x48000008 0xFFFFFFFF')
        command('sysbus WriteDoubleWord 0x4800000C 3')
        assert int(command('sysbus ReadDoubleWord 0x48000010').strip(),0)==0x55555555
        assert int(command('sysbus ReadByte 0x48000004').strip(),0)==0
        command('sysbus WriteByte 0x48000000 1')
        command('sysbus WriteDoubleWord 0x48000008 0x80000000')
        command('sysbus WriteDoubleWord 0x4800000C 0xFFFFFFFF')
        assert int(command('sysbus ReadDoubleWord 0x48000010').strip(),0)==0x80000000
        command('sysbus WriteDoubleWord 0x48000018 81')
        assert int(command('sysbus ReadDoubleWord 0x48000010').strip(),0)==9
        # The new shared-input-latch rule is an explicit C0 opt-in.
        assert int(command('sysbus ReadDoubleWord 0x4800000C').strip(),0)==0xFFFFFFFF
    finally:
        host.close()


def test_capture_interrupt_quirk_is_c0_only(tmp_path):
    from tools.pp_renode.platform import generate
    platform = generate("ev29g58a", tmp_path, revision=2)
    assert "captureFlagOnInjection: false" in platform.repl.read_text(encoding="utf8")
    table = next(p for p in platform.tables if p.name == "dsu.txt")
    did = next(line for line in table.read_text().splitlines() if line.startswith("reg DID "))
    assert (int(did.split()[7], 0) >> 8) & 15 == 2
    b0 = generate("ev29g58a",tmp_path/"b0",revision=1).repl.read_text(encoding="utf8")
    assert all(rule not in b0 for rule in ["captureFlagOnInjection: false","dataCounterGatedSerr: true","mainCounterGatedSerr: true","localEnableProtection: true","bufferCommandWait: true","dataEmptyWriteTimeNs: 18750","observedC0: true","PP_DivasIOBus","observedGpSharing: true"])
    assert not any('RecordSystemResetRequest' in c for c in generate('ev29g58a',tmp_path/'b0-again',revision=1).setup)


@pytest.mark.parametrize('policy',[None,'data','main','both'])
def test_counter_rules_opt_in_independently_per_array_and_preserve_defaults(tmp_path,policy):
    """Backend isolation control; this does not qualify physical debugger ECC."""
    import json
    from tools.pp_renode.host import Host,MONITOR_ERROR
    from tools.pp_renode.platform import generate
    from tools.pp_renode.run import find_renode,RenodeNotFound,_monitor_path
    try:find_renode()
    except RenodeNotFound as exc:pytest.skip(str(exc))
    platform=generate('ev29g58a',tmp_path/'platform',revision=2)
    text=platform.repl.read_text()
    for array in ('data','main'):
        line=f'    {array}CounterGatedSerr: true\n';assert text.count(line)==1
        if policy not in (array,'both'):text=text.replace(line,'')
    platform.repl.write_text(text,encoding='utf8')
    device=json.loads((ROOT/'devices/pic32cm5164jh01048.json').read_text())
    instance=next(i for i in device['instances'] if i['name']=='NVMCTRL')
    registers={r['name']:instance['base']+r['offset'] for r in device['ips'][instance['ip']]['views'][0]['registers']}
    host=Host()
    try:
        for array,address in [('main',0x7F000),('data',0x400C00)]:
            for mode in (4,5):
                for count in (0,2):
                    host.begin(tmp_path/f'{array}-{mode}-{count}.log')
                    def command(text):
                        said=host.execute(text);assert MONITOR_ERROR not in said,said;return said
                    def write(name,value,width='DoubleWord'):command(f'sysbus Write{width} {registers[name]} {value}')
                    def read(name):return int(command(f'sysbus ReadDoubleWord {registers[name]}').strip(),0)
                    command('mach create "ecc-isolation"');command('machine LoadPlatformDescription @'+_monitor_path(platform.repl))
                    command(f'sysbus WriteDoubleWord {address} 0xA5A5A5A5')
                    command(f'sysbus WriteDoubleWord {address+4} 0x12345678')
                    write('DBGCTRL',4,'Byte')  # debugger notification mode2
                    write('ECCCTRL',count<<8);write('FFLTADR',address);write('FFLTPTR',3|(5<<16))
                    write('FLTCTRL',(mode<<12)|2,'Word')
                    command(f'sysbus ReadDoubleWord {address}')
                    single=mode==4;gated=policy in (array,'both')
                    serr=count==0 if gated or single else True
                    assert read('INTFLAG')==(1|(0x100 if serr else 0)|(0 if single else 0x200))
                    kind=((1 if count==0 else 0)|(0 if single else 2)) if gated else (1 if single else 2)
                    assert read('FFLTSYN')==(kind<<16)|(0x23 if single else 0x60)
                    assert read('ECCCTRL')==((max(count-1,0) if single else count)<<8)
    finally:host.close()


@pytest.mark.parametrize('revision',[None,1,2])
def test_tc_software_reset_rule_requires_exact_c0_revision(tmp_path,revision):
    from tools.pp_renode.platform import generate
    text=generate('ev29g58a',tmp_path,revision=revision).repl.read_text()
    assert text.count('preserveDebugOnSoftwareReset: true')==(8 if revision==2 else 0)


@pytest.mark.parametrize('opt_in',[False,True])
def test_tc_debug_retention_opt_in_preserves_public_reset_and_generic_default(tmp_path,opt_in):
    """Backend reset isolation; physical holdout covers the actual C0 instances."""
    import json
    from tools.pp_renode.host import Host,MONITOR_ERROR
    from tools.pp_renode.platform import generate
    from tools.pp_renode.run import find_renode,RenodeNotFound,_monitor_path
    try:find_renode()
    except RenodeNotFound as exc:pytest.skip(str(exc))
    platform=generate('ev29g58a',tmp_path/'platform',revision=2)
    text=platform.repl.read_text();line='    preserveDebugOnSoftwareReset: true\n';assert text.count(line)==8
    if not opt_in:platform.repl.write_text(text.replace(line,''),encoding='utf8')
    device=json.loads((ROOT/'devices/pic32cm5164jh01048.json').read_text())
    def registers(name):
        inst=next(i for i in device['instances'] if i['name']==name)
        return {r['name']:inst['base']+r['offset'] for r in device['ips'][inst['ip']]['views'][0]['registers']}
    host=Host()
    try:
        host.begin(tmp_path/'tc-reset-isolation.log')
        def command(value):
            said=host.execute(value);assert MONITOR_ERROR not in said,said;return said
        command('mach create "tc-reset-isolation"');command('machine LoadPlatformDescription @'+_monitor_path(platform.repl))
        mclk=registers('MCLK');gclk=registers('GCLK')
        for name in ('APBCMASK','APBDMASK'):command(f'sysbus WriteDoubleWord {mclk[name]} 0xFFFFFFFF')
        command(f'sysbus WriteDoubleWord {gclk["GENCTRL"]} 0x10106')
        for channel in range(30,36):command(f'sysbus WriteDoubleWord {gclk["PCHCTRL"]+4*channel} 0x40')
        for n in range(8):
            r=registers('TC'+str(n))
            def write(name,value,width='Byte'):command(f'sysbus Write{width} {r[name]} {value}')
            def read(name,width='Byte'):return int(command(f'sysbus Read{width} {r[name]}').strip(),0)
            for mode in (0,4,0):
                for debug in (0,1,1,0):
                    write('CTRLA',mode,'DoubleWord')
                    write('DBGCTRL',debug);write('CTRLA',1,'DoubleWord')
                    assert read('DBGCTRL')==(debug if opt_in else 0)
                    assert read('CTRLA','DoubleWord')==0
            write('DBGCTRL',1);command(f'sysbus.tc{n} Reset')
            assert read('DBGCTRL')==0  # full peripheral/system reset is distinct
    finally:host.close()


@pytest.mark.parametrize('value',[0x12340004,0x05FA0000])
def test_invalid_or_non_request_aircr_write_cannot_latch_software_reset(tmp_path,value):
    from tools.pp_renode.host import Host, MONITOR_ERROR
    from tools.pp_renode.platform import generate
    from tools.pp_renode.run import find_renode, RenodeNotFound, _monitor_path
    try:find_renode()
    except RenodeNotFound as exc:pytest.skip(str(exc))
    platform=generate('ev29g58a',tmp_path/'platform',revision=2);host=Host()
    try:
        host.begin(tmp_path/'reset-cause.log')
        def command(text):
            said=host.execute(text);assert MONITOR_ERROR not in said,said;return said
        command('mach create "aircr-negative"')
        command('machine LoadPlatformDescription @'+_monitor_path(platform.repl))
        for c in platform.setup:command(c)
        command('sysbus WriteDoubleWord 0xE000ED0C '+hex(value))
        command('machine Reset')
        assert int(command('sysbus ReadByte 0x40000C00').strip(),0)==0x10
    finally:host.close()


@pytest.mark.parametrize("revision", [-1,16,True])
def test_invalid_revision_cannot_be_written_into_generated_did(tmp_path,revision):
    from tools.pp_renode.platform import generate
    with pytest.raises(ValueError,match="revision"):
        generate("ev29g58a",tmp_path,revision=revision)


def check_contract(board, target, machine, app, revision=None):
    cc = shutil.which("arm-none-eabi-gcc")
    make = shutil.which("make")
    if sys.platform == "win32":
        cc = "C:/msys64/ucrt64/bin/arm-none-eabi-gcc.exe"
        make = "C:/msys64/ucrt64/bin/mingw32-make.exe"
    if not cc or not make or not Path(cc).is_file() or not Path(make).is_file():
        pytest.skip("GNU Arm compiler and make are required")
    folder = ROOT / "build"
    folder.mkdir(exist_ok=True)
    if " " in str(folder):
        pytest.skip("The existing hello Makefile requires a build directory without spaces")
    with tempfile.TemporaryDirectory(prefix="pp-peripheral-regression-", dir=folder) as tmp:
        out = Path(tmp).resolve()
        assert out.parent == folder.resolve()
        env = dict(os.environ, PATH=str(Path(cc).parent) + os.pathsep + os.environ.get("PATH", ""))
        cmd = [make, "-j2", "BOARD=" + target, "APP=" + app, "BUILD=" + out.as_posix(),
               "CROSS=" + Path(cc).with_name("arm-none-eabi-").as_posix()]
        if sys.platform == "win32":
            cmd.append("SHELL=C:/msys64/usr/bin/sh.exe")
        built = subprocess.run(cmd, cwd=ROOT / "firmware/hello", capture_output=True, text=True, timeout=90, env=env)
        assert built.returncode == 0, built.stderr[-4000:]
        result = run(RunOptions(elf=out / (app + ".elf"), engine="renode", machine=machine, timeout_s=60, revision=revision))
        assert result.status == "exit" and result.firmware_exit == 0, result.uart + str(result.detail)
        if app=="ccl" and board=="ev29g58a":
            assert "io-low=0x00 io-high=0x01 ok" in result.uart
        assert result.diagnostics["available"]
        assert result.unimplemented_summary["total"] == 0, result.unimplemented_summary
