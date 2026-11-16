"""Logging availability must be proven; missing logs never become clean coverage."""
from pathlib import Path
import re

import pytest
from tools.pp_renode.diagnostics import markers, marker_command, summarize


def test_diagnostics_require_ordered_debug_markers_and_classify_observed_gaps():
    begin, end = markers("test")
    log = f"""[12:00:00] [DEBUG] {begin}
[12:00:00] [INFO] cpu: setup complete
[12:00:00] [WARNING] sysbus.adc: adc.CTRLA: unimplemented write, offset 0x0
[12:00:00] [DEBUG] dma: mode not modelled
[12:00:00] [WARNING] sysbus: ReadDoubleWord from non existing peripheral at 0xDEADBEEC
[12:00:00] [ERROR] cpu: unexpected exception
[12:00:00] [DEBUG] {end}
"""
    d = summarize(log, "test")
    assert d["available"] and d["begin_observed"] and d["end_observed"]
    assert d["summary"]["counts"] == {"unimp": 2, "guest_error": 1, "other": 1}
    assert d["warning_count"] == 2 and d["error_count"] == 1
    for missing in ("", log.replace(begin, "other"), log.replace(end, "other"), f"[DEBUG] {end}\n[DEBUG] {begin}"):
        assert not summarize(missing, "test")["available"]


def test_diagnostic_samples_are_bounded():
    begin, end = markers("test")
    d = summarize(f"[DEBUG] {begin}\n" + ("[WARNING] adc: unsupported " + "x" * 5000 + "\n") * 80 + f"[DEBUG] {end}", "test")
    assert len(d["tail"]) == 32 and all(len(s) <= 2048 for s in d["tail"])
    assert d["summary"]["counts"]["unimp"] == 80


@pytest.mark.skipif(__import__('sys').platform != 'win32', reason="Windows short-path regression")
def test_new_log_path_under_spaces_uses_existing_ancestor(tmp_path):
    from tools.pp_renode.run import _monitor_path
    folder = tmp_path / "folder with spaces"
    folder.mkdir()
    path = folder / "new.log"
    resolved = _monitor_path(path)
    # On a volume with short names disabled the path may still contain spaces;
    # the actual runtime integration below also exercises this user's profile.
    assert Path(resolved).parent.samefile(folder)
    assert Path(resolved).name == "new.log" and not path.exists()


def test_actual_renode_generic_and_unmapped_accesses_reach_the_diagnostic_log(tmp_path):
    from tools.pp_renode.run import find_renode, RenodeNotFound, _monitor_path
    from tools.pp_renode.platform import generate
    from tools.pp_renode.host import Host
    try:
        find_renode()
    except RenodeNotFound as exc:
        pytest.skip(str(exc))
    plat = generate("ev29g58a", tmp_path / "platform")
    repl = plat.repl.read_text()
    match = re.search(r"(\w+): Miscellaneous.PP_RegBlock @ sysbus (0x[0-9A-Fa-f]+)", repl)
    assert match, "The test needs an actual generic peripheral on this platform"
    log = tmp_path / "observed.log"
    host = Host()
    begin, end = markers("actual")
    try:
        host.begin(log)
        for command in ["logLevel -1 file", marker_command(begin), 'mach create "diagnostic-test"',
                        f"machine LoadPlatformDescription @{_monitor_path(plat.repl)}",
                        f"sysbus ReadDoubleWord {match[2]}", "sysbus ReadDoubleWord 0xDEADBEEC",
                        marker_command(end, drain=True), 'logLevel 1 file']:
            said = host.execute(command)
            assert "There was an error executing command" not in said, said
        host.end()
    finally:
        host.close()
    d = summarize(log.read_text(), "actual")
    assert d["available"], log.read_text()
    assert d["summary"]["counts"]["unimp"] > 0, log.read_text()
    assert d["summary"]["counts"]["guest_error"] > 0, log.read_text()


def test_queued_diagnostics_are_drained_before_level_restore(tmp_path, request):
    """Force a slow consumer; the marker must seal queued evidence before teardown.

    Only this owned test host pauses Renode's asynchronous consumer. Reflection
    is test stimulus for the reviewed 1.17 logger, never production behavior.
    """
    from tools.pp_renode.host import Host, MONITOR_ERROR
    from tools.pp_renode.run import find_renode, RenodeNotFound
    try:
        find_renode()
    except RenodeNotFound as exc:
        pytest.skip(str(exc))
    host = Host()
    log = tmp_path / 'queued.log'
    begin, end = markers('queued')
    try:
        host.begin(log)
        commands = [
            'logLevel -1 file', marker_command(begin),
            'python "from Antmicro.Renode.Logging import Logger; Logger.Flush()"',
            'python "from Antmicro.Renode.Core import EmulationManager; '
            'from System.Reflection import BindingFlags; '
            'logger = EmulationManager.Instance.CurrentEmulation.CurrentLogger; '
            'assert not logger.SynchronousLogging; '
            "stop = logger.GetType().GetMethod('StopLoggingThread', BindingFlags.Instance | BindingFlags.NonPublic); "
            'assert stop is not None; stop.Invoke(logger, None)"',
            'python "from Antmicro.Renode.Logging import Logger, LogLevel; '
            "Logger.Log(LogLevel.Debug, 'adc: mode not modelled'); "
            "Logger.Log(LogLevel.Warning, 'sysbus: ReadDoubleWord from non existing peripheral at 0xDEADBEEC'); "
            "Logger.Log(LogLevel.Error, 'cpu: unexpected exception')\"",
            marker_command(end, drain=True),
            'logLevel 1 file',
            # A late drain cannot recover Debug entries already filtered out.
            'python "from Antmicro.Renode.Logging import Logger; Logger.Flush(); '
            "Logger.Warning('cpu: after-marker sentinel'); Logger.Flush()\"",
        ]
        for command in commands:
            said = host.execute(command)
            assert MONITOR_ERROR not in said, said
        host.end()
    finally:
        host.close()
    text = log.read_text(encoding='utf8')
    request.node.user_properties.append(('log_path', str(log)))
    d = summarize(text, 'queued')
    assert d['begin_observed'], text
    assert d['available'], text
    assert d['summary']['counts'] == {'unimp': 1, 'guest_error': 1, 'other': 1}, text
    assert d['warning_count'] == 1 and d['error_count'] == 1, text
    assert all('after-marker sentinel' not in line for line in d['tail']), text
