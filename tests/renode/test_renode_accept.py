# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Acceptance suites on Renode (tools/pp_accept/renode.py): the same steps
and verdicts as on QEMU, what maps across, and what is skipped and why.
The Renode runs skip without Renode or without the suite's images."""

import json
from pathlib import Path

import pytest

from tools.pp_accept import fleet, renode
from tools.pp_accept.scenario import ScenarioResult
# Imported before any test fakes find_renode, so its own binding is real
import tools.pp_renode.session  # noqa: F401,E402

ROOT = Path(__file__).resolve().parents[2]
MC00 = ROOT / "acceptance" / "pic32cm_mc00_curiosity_pro.yaml"


def _renode():
    from tools.pp_renode.run import RenodeNotFound, find_renode
    try:
        find_renode()
    except RenodeNotFound as exc:
        pytest.skip(str(exc))


def _elves(suite: str) -> Path:
    d = fleet.elves_home() / suite
    if not d.is_dir():
        pytest.skip(f"no images in {d} (py -m tools.pp_accept build)")
    return d


def test_qom_names_become_renode_names():
    assert renode.camel("tamper-in") == "TamperIn"
    assert renode.camel("ain") == "Ain"
    assert renode.camel("spi-loopback") == "SpiLoopback"
    assert renode.instance("/machine/soc/adc0") == "sysbus.adc0"
    assert renode.set_command("/machine/soc/sdadc ain 3=1650") == \
        'sysbus.sdadc Ain "3=1650"'
    assert renode.monitor_value("0x80000000") == "0x80000000"
    assert renode.monitor_value("on") == "true"
    with pytest.raises(renode.Unsupported):
        renode.instance("/machine/ext1-click")


def test_a_qemu_global_sets_every_instance_of_its_model():
    models = {"sercom0": "PP_Sercom", "sercom1": "PP_Sercom", "tc0": "PP_Tc"}
    assert renode.globals_to_commands(
        ("-global", "mchp-sercom.spi-loopback=on"), models) == [
        "sysbus.sercom0 SpiLoopback true", "sysbus.sercom1 SpiLoopback true"]
    with pytest.raises(renode.Unsupported):
        renode.globals_to_commands(("-global", "mchp-dac.x=1"), models)
    with pytest.raises(renode.Unsupported):
        renode.globals_to_commands(("-icount", "shift=5"), models)


def test_the_platform_says_which_blocks_are_plain():
    repl = ("cpu: CPU.CortexM @ sysbus\n    cpuType: \"cortex-m0+\"\n\n"
            "mclk: Miscellaneous.PP_RegBlock @ sysbus 0x40000800\n"
            "    table: \"x\"\n\n"
            "oscctrl: Miscellaneous.PP_RegBlock @ sysbus 0x40001000\n"
            "    clockSource: true\n\n"
            "sercom0: Miscellaneous.PP_Sercom @ sysbus 0x42000400\n")
    models = renode.instances(repl)
    assert models == {"cpu": "CortexM", "mclk": "PP_RegBlock",
                      "oscctrl": "PP_RegBlock/clock", "sercom0": "PP_Sercom"}
    assert renode.watched(models) == [
        "sysbus LogPeripheralAccess sysbus.mclk true"]


def test_the_backlog_is_read_from_renodes_log():
    """Writes to plain register files, capped per register as pp-qemu's
    log is, and accesses that reach no peripheral; reads are not counted."""
    line = ("[23:46:01.9325]  [INFO] mclk: [cpu: 0x476] WriteUInt32 to 0x1C "
            "(unknown), value 0x2\n")
    log = (line * 12 +
           "[23:46:01.9429]  [INFO] mclk: [cpu: 0x5A0] ReadUInt32 from 0x1C "
           "(unknown), returned 0x2\n"
           "[23:46:01.9500]  [INFO] sercom0: [cpu: 0x5A0] WriteUInt32 to 0x0 "
           "(unknown), value 0x2\n"
           "[23:46:03.9626]  [WARNING] sysbus: [cpu: 0x10] ReadDoubleWord "
           "from non existing peripheral at 0x60000000.\n")
    got = renode.backlog(log, {"mclk": "PP_RegBlock", "sercom0": "PP_Sercom"})
    assert got["instances"] == {"mclk": renode.PER_REGISTER, "unmapped": 1}
    assert got["total"] == renode.PER_REGISTER + 1
    assert renode.backlog("", {})["total"] == 0


def test_what_renode_cannot_see_is_named_not_judged():
    res = ScenarioResult("m", "e", uart="hello", engine="renode",
                         unobserved=["pads"])
    pads = {"PA24": {"hz": [1, 3]}}
    ex = {"verdict": "pass", "expect": {"uart": ["hello"], "pads": pads}}
    assert fleet.judge(ex, res) == ("pass", "not observed on renode: pads")
    assert fleet.judge({"verdict": "pass", "expect": {"pads": pads}}, res)[0] \
        == "unchecked"
    assert fleet.judge({"verdict": "pass", "expect": {"uart": ["no"]}},
                       res)[0] == "FAIL"
    # On QEMU, the same pads are judged
    assert fleet.check({"pads": pads}, ScenarioResult("m", "e"))


def test_a_board_renode_cannot_run_is_skipped_whole(monkeypatch, tmp_path):
    from tools.pp_renode import run as prun
    monkeypatch.setattr(prun, "find_renode", lambda: Path("renode.exe"))
    assert "Renode CPU" in renode.why_not("avr128da48-cnano")
    assert renode.why_not("no-such-machine").startswith("no board")
    assert renode.why_not("pic32cm-mc00-cpro") is None
    suite = tmp_path / "avr.yaml"
    suite.write_text("machine: avr128da48-cnano\nexamples:\n"
                     "  blink: {verdict: pass}\n", encoding="utf-8")
    rows = fleet.run([suite], tmp_path, jobs=1, log=lambda *_: None,
                     engine="renode")["avr"]
    assert rows["blink"]["state"] == "skip"
    assert "Renode CPU" in rows["blink"]["detail"]


def test_two_runs_side_by_side():
    q = {"s": {"a": {"state": "pass"}, "b": {"state": "pass"}}}
    r = {"s": {"a": {"state": "pass"}, "b": {"state": "skip",
                                             "detail": "no SpiLoopback"}}}
    text = fleet.versus(q, r)
    assert "* s/b" in text and "  s/a" in text
    assert text.endswith("1 the same, 1 differ")


def test_usart_echo_on_renode():
    """MC00 usart_echo_interrupt on Renode: the echo and the LED as on
    QEMU. Its backlog is Renode's (here: what the platform leaves plain)."""
    _renode()
    elves = _elves("pic32cm_mc00_curiosity_pro")
    row = fleet.one(MC00, "sercom__usart__usart_echo_interrupt", elves,
                    "renode")
    assert row["engine"] == "renode" and row["virtual_s"] >= 2.0, row
    assert "0123456789" in row["uart"], row
    assert row["leds"]["LED0"] >= 2, row          # off at start, then toggled
    assert row["backlog"]["source"] == "renode log"
    assert row["state"] in ("pass", "FAIL"), row
    if row["state"] == "FAIL":                    # only the backlog may fail
        assert row["detail"].startswith("backlog"), row


def test_a_set_before_start_reaches_the_model():
    """sdadc_sample: "set ... ain 3=1650" first, so the very first
    conversion sees 1.65 V, as on QEMU."""
    _renode()
    elves = _elves("pic32cm_mc00_curiosity_pro")
    row = fleet.one(MC00, "sdadc__sdadc_sample", elves, "renode")
    first = row["uart"].split("SDADC Count = ")[1][:6]
    assert first == "0x4000", row["uart"]


def test_a_property_the_model_lacks_skips_the_row():
    """spi_self_loopback needs -global mchp-sercom.spi-loopback=on: on
    Renode, PP_Sercom's SpiLoopback, or a skip that says so."""
    _renode()
    elves = _elves("pic32cm_mc00_curiosity_pro")
    row = fleet.one(MC00, "sercom__spi__spi_self_loopback_interrupt", elves,
                    "renode")
    if row["state"] == "skip":
        assert "SpiLoopback" in row["detail"], row
    else:
        assert row["state"] == "pass", row


def test_speed_runs_an_image_to_its_exit():
    """tools/pp_renode/speed.py, the source of the doc's Renode timings."""
    import asyncio
    from tools.pp_renode.speed import measure
    _renode()
    elf = ROOT / "firmware" / "hello" / "build" / "pic32cm_mc00_cpro" / "spin.elf"
    if not elf.is_file():
        pytest.skip("spin.elf not built (make -C firmware/hello "
                    "BOARD=pic32cm_mc00_cpro APP=spin)")
    got = asyncio.run(measure(elf, "ev15n46a", 32))
    assert got["exit"] == "PP:EXIT 0", got
    assert got["run_s"] > 0 and got["virtual_s"] >= 2.0, got


def test_the_cli_takes_the_engine(capsys, tmp_path, monkeypatch):
    from tools.pp_accept.__main__ import main
    from tools.pp_renode import run as prun
    monkeypatch.setattr(prun, "find_renode", lambda: Path("renode.exe"))
    suite = ROOT / "acceptance" / "avr128da48_curiosity_nano.yaml"
    assert main(["fleet", "--engine", "renode", "--suites", suite.stem,
                 "--elves", str(tmp_path), "--out", str(tmp_path)]) == 0
    out = json.loads((tmp_path / "fleet-renode.json").read_text())
    assert {r["state"] for r in out[suite.stem].values()} == {"skip"}
    assert not (tmp_path / "fleet.json").exists()
