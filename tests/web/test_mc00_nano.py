"""Required Nano acceptance: exact facts, generated outputs and real firmware."""
import asyncio
import copy
import json
import time
from pathlib import Path
import pytest
from scripts.onboard_board import preflight, outputs
from tools.pp_web.session import Session
from tools.pp_web.bench import header_holes

ROOT=Path(__file__).resolve().parents[2]
MANIFEST=ROOT/'board_support/ev10n93a/manifest.json'
BUILD=ROOT/'firmware/hello/build/pic32cm_mc00_cnano'


def test_generated_board_contract():
    m=json.loads(MANIFEST.read_text())
    report=preflight(m)
    assert report['exact_device']=='PIC32CM1216MC00032'
    c=report['related_device_comparison']
    assert c['same_ip_versions'] and c['same_memory_map'] and c['same_interrupts']
    assert c['signature']==0x11070100 and c['reference_signature']==0x11070106
    assert c['instance_differences']['PORT']['current']['params']['GROUPS']=='1'
    assert c['instance_differences']['PORT']['reference']['params']['GROUPS']=='2'
    assert m['clocks']['xosc32k_hz']==0
    assert b'PIC32CM' in (ROOT/'firmware/hello/dfp/startup_pic32cm1216mc00032.c').read_bytes()
    for p,text in outputs(m).items():
        assert p.read_text(encoding='utf-8')==text, f'regenerate {p}'
    b=json.loads((ROOT/'tools/pp_web/boards/ev10n93a/board.json').read_text())
    assert b['leds'][0]['pin']=='PA23' and b['leds'][0]['active_low']
    assert b['buttons'][0]['pin']=='PA22' and not b['buttons'][0]['external_pullup']
    holes=header_holes(b)
    assert holes['hole:J200.3.1']['net']=='pin:PA00'
    assert holes['hole:J200.4.1']['net']=='pin:PA01'
    # Debug/power-control references must not pretend to be runnable GPIOs.
    assert not holes['hole:J200.32.1']['net']
    assert not holes['hole:J200.33.1']['net']
    assert (ROOT/'tools/pp_web/boards/ev10n93a/top.svg').is_file()


def test_preflight_rejects_incompatible_facts():
    m=json.loads(MANIFEST.read_text())
    for field,value in [('device','pic32cm1216mc00048'),('package','TQFP100'),('cpu','cortex-m4')]:
        bad=copy.deepcopy(m);bad[field]=value
        with pytest.raises((ValueError,StopIteration)):preflight(bad)
    bad=copy.deepcopy(m);bad['uart']['tx']='PA18'
    with pytest.raises(ValueError,match='UART pin mux'):preflight(bad)
    bad=copy.deepcopy(m);bad['uart']['irq']=58
    with pytest.raises(ValueError,match='IRQ'):preflight(bad)


@pytest.mark.qemu
def test_nano_button_and_blinky(qemu_path,qemu_machines):
    # This is a release gate, so missing required firmware/model must fail, not skip.
    assert 'pic32cm-mc00-cnano' in qemu_machines
    assert (BUILD/'blinky.elf').is_file()
    async def run():
        samples=[];uart=[]
        def emit(m):
            if m['type']=='pins':samples.append((time.monotonic(),m['pins']['a'][23][1]>.5))
            if m['type']=='uart':uart.append(m['data'])
        s=Session('pic32cm-mc00-cnano',BUILD/'blinky.elf',emit)
        await s.start()
        assert s.groups == ("a",)
        try:
            await asyncio.sleep(2)
            slow=samples[:];cut=len(samples)
            await s.press('sw0',True);await asyncio.sleep(1)
            fast=samples[cut:]
            await s.press('sw0',False);await asyncio.sleep(.3)
        finally:await s.stop()
        return slow,fast,''.join(uart)
    slow,fast,uart=asyncio.run(run())
    transitions=lambda x:sum(a[1]!=b[1] for a,b in zip(x,x[1:]))
    assert 'EV10N93A' in uart and 'SW0 pressed' in uart
    assert 5<=transitions(slow)<=10,slow
    assert transitions(fast)>=7,fast


@pytest.mark.qemu
def test_nano_uart_receive_and_transmit(qemu_path,qemu_machines):
    assert 'pic32cm-mc00-cnano' in qemu_machines
    assert (BUILD/'uart_echo.elf').is_file()
    async def run():
        uart=[]
        s=Session('pic32cm-mc00-cnano',BUILD/'uart_echo.elf',lambda m:uart.append(m['data']) if m['type']=='uart' else None)
        await s.start()
        assert s.groups == ("a",)
        try:
            for _ in range(40):
                if 'UART ready' in ''.join(uart):break
                await asyncio.sleep(.05)
            await s.uart_send('Nano loopback 123\n')
            for _ in range(40):
                if 'Nano loopback 123' in ''.join(uart):break
                await asyncio.sleep(.05)
        finally:await s.stop()
        return ''.join(uart)
    assert 'Nano loopback 123' in asyncio.run(run())


def test_strict_acceptance_rejects_missing_firmware(tmp_path):
    from tools.pp_accept.__main__ import main
    suite=ROOT/'acceptance/mc00_curiosity_nano.yaml'
    assert main(['suite',str(suite),'--elves',str(tmp_path),'--strict'])==1


def test_runtime_gate_rejects_missing_inputs(tmp_path):
    from scripts.onboard_board import main
    assert main([str(MANIFEST),'--check','--sources',str(tmp_path)])==1
