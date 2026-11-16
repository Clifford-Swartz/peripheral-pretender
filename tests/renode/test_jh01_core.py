"""Holdouts for the measured C0 SysTick integration, without executing firmware."""
import pytest
from tools.pp_renode.host import Host, MONITOR_ERROR
from tools.pp_renode.platform import generate
from tools.pp_renode.run import find_renode, RenodeNotFound, _monitor_path


def test_alignment_trap_bit_is_read_only_across_writes_and_reset(tmp_path):
    try:
        find_renode()
    except RenodeNotFound as exc:
        pytest.skip(str(exc))
    platform = generate('ev29g58a', tmp_path/'platform', revision=2)
    host = Host()
    try:
        host.begin(tmp_path/'ccr.log')
        def command(text):
            said=host.execute(text)
            assert MONITOR_ERROR not in said,said
            return said
        command('mach create "c0-ccr-holdout"')
        command('machine LoadPlatformDescription @'+_monitor_path(platform.repl))
        command('cpu IsHalted true')
        for value in [0,8,0x200,0x208,0]:
            command(f'sysbus WriteDoubleWord 0xE000ED14 {value:#x}')
            assert int(command('sysbus ReadDoubleWord 0xE000ED14').strip(),0)&8==8
        command('machine Reset')
        command('cpu IsHalted true')
        assert int(command('sysbus ReadDoubleWord 0xE000ED14').strip(),0)&8==8
    finally:
        host.close()


def test_stopped_clear_reload_orders_countflag_and_reset(tmp_path):
    try:
        find_renode()
    except RenodeNotFound as exc:
        pytest.skip(str(exc))
    platform = generate('ev29g58a', tmp_path/'platform', revision=2)
    host = Host()
    try:
        host.begin(tmp_path/'systick.log')
        def command(text):
            said = host.execute(text)
            assert MONITOR_ERROR not in said, said
            return said
        def read(offset):
            return int(command(f'sysbus ReadDoubleWord {0xE000E000+offset:#x}').strip(), 0)
        def write(offset, value):
            command(f'sysbus WriteDoubleWord {0xE000E000+offset:#x} {value:#x}')
        command('mach create "c0-systick-holdouts"')
        command('machine LoadPlatformDescription @'+_monitor_path(platform.repl))
        command('cpu PerformanceInMips 48')
        command('cpu MaximumBlockSize 1')
        command('cpu IsHalted true')
        assert read(0x1C) == 0x40000000
        for before, after in [(31, 63), (65535, 0xFFFFFF), (0, 127)]:
            write(0x10, 0)
            write(0x14, before)
            write(0x18, 0x123456)  # Any legal 24-bit value clears; not a load.
            assert read(0x18) == 0
            write(0x14, after)
            assert read(0x18) == 0
            assert read(0x10) & 0x10000 == 0
            write(0x10, 5)
            assert read(0x18) == after
        # VAL reads must not consume the sticky wrap indication.
        write(0x10, 0)
        write(0x14, 47)
        write(0x18, 0)
        write(0x10, 5)
        # A debugger-halted CPU stops the stock SysTick clock. Run only a
        # two-byte branch to itself in owned SRAM, with TICKINT disabled.
        command('sysbus WriteWord 0x20000000 0xE7FE')
        command('cpu PC 0x20000000')
        command('cpu IsHalted false')
        command('emulation RunFor "0.001"')
        command('cpu IsHalted true')
        write(0x10, 4)
        stopped = read(0x18)
        assert read(0x18) == stopped
        assert read(0x10) & 0x10000
        assert read(0x10) & 0x10000 == 0
        write(0x18, 0)
        assert read(0x18) == 0
        command('machine Reset')
        command('cpu IsHalted true')
        assert read(0x10) & 1 == 0
        write(0x14, 999)
        write(0x18, 0)
        write(0x10, 5)
        assert read(0x18) == 999
        assert read(0x1C) == 0x40000000
    finally:
        host.close()
