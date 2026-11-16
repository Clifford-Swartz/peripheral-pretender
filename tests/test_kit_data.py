# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Kits are data: a board.json with a "kit" block is a machine, with nothing
compiled for it. These tests run boards pp-qemu has never heard of, and move
a fact to see the behaviour move with it, so that a pass cannot mean a default
inside the engine did the work."""

import json
from pathlib import Path

import pytest

from tools.pp import kits, new_board
from tools.pp.qemu import _query, find_qemu, list_chips, list_machines, \
    exe_name, machine_target, parse_machine_list
from tools.pp.runner import RunOptions, run

ROOT = Path(__file__).resolve().parents[1]
BOARDS = ROOT / "tools" / "pp_web" / "boards"
FACTS = sorted((ROOT / "playbooks" / "kits").glob("*.yaml"))


def custom_board(tmp_path, monkeypatch, base, machine="my-board", device=None,
                 **facts):
    """A copy of board @base under a machine name no engine has, on the
    board search path. @facts go in its "kit" block."""
    board = json.loads((BOARDS / base / "board.json").read_text("utf-8"))
    board["machine"] = machine
    board["id"] = machine
    board["device"] = device or board["device"]
    board["kit"].update({k.replace("_", "-"): v for k, v in facts.items()})
    folder = tmp_path / machine
    folder.mkdir()
    (folder / "board.json").write_text(json.dumps(board), "utf-8")
    monkeypatch.setenv("PP_BOARDS", str(tmp_path))
    return board


def hello_of(base):
    board = json.loads((BOARDS / base / "board.json").read_text("utf-8"))
    elf = (ROOT / board["demo_elf"]).with_name("hello.elf")
    if not elf.is_file():
        pytest.skip(f"{elf} not built")
    return elf


def test_expand_keeps_everything_else_as_it_was():
    assert kits.expand("mps2-an385") == "mps2-an385"
    assert kits.expand("pic32cm-mc00-cpro,dgi=dgi") == \
        "pic32cm-mc00-cpro,dgi=dgi"


def test_expand_a_kit_with_options():
    line = kits.expand("same54-xpro,wired=x=y").split(",")
    assert line[0] == "mchp-kit"
    assert line[-1] == "wired=x=y"
    assert {"chip=atsame54p20a-soc", "xosc1-hz=12000000", "led0-pad=PC18",
            "sw0-pad=PB31", "vcom=2", "qspi-flash=n25q256a13",
            "qspi-cs=PB11", "eeprom-addr=0x56"} <= set(line)


def test_active_high_led_and_pull_up_are_stated():
    line = kits.expand("attiny817-xmini").split(",")
    assert line[0] == "avr8x-kit"
    assert {"led0-high=on", "sw0-pullup=on", "vcom=0"} <= set(line)
    assert "led0-high=on" not in kits.expand("samd21-xpro")
    assert "sw0-pullup=on" not in kits.expand("samd21-xpro")


def test_targets_follow_the_kit():
    assert machine_target("attiny817-xpro") == "avr"
    assert machine_target("attiny817-xpro,trace=t") == "avr"
    assert machine_target("avr64ea48-cnano") == "avr"
    assert machine_target("samd21-xpro") == "arm"
    assert machine_target(None) == "arm"
    # PIC32 MIPS kits run on qemu-system-mipsel (target "mips")
    assert machine_target("pic32mx470-curiosity") == "mips"
    assert exe_name("mips").startswith("qemu-system-mipsel")


def test_every_kit_names_a_chip_we_have_data_for():
    devices = {p.stem for p in (ROOT / "devices").glob("*.json")}
    assert len(kits.kits()) >= 56
    for board in kits.kits().values():
        assert board["device"] in devices, board["id"]


@pytest.mark.parametrize("path", FACTS, ids=lambda p: p.stem)
def test_new_board_writes_the_block_a_board_has(path):
    facts = new_board.load(path)
    board = json.loads((BOARDS / facts["id"] / "board.json").read_text("utf-8"))
    assert new_board.kit_block(facts) == board["kit"]
    button = next(b for b in board["buttons"] if b["action"] == "sw0")
    assert bool(facts["sw"].get("pullup")) == bool(button.get("pullup"))


@pytest.mark.qemu
def test_no_kit_is_compiled_in(kit_qemu):
    """The board's file is the only place a kit's facts live."""
    for target_machine in ("samd21-xpro", "attiny817-xpro"):
        qemu, _ = kit_qemu(target_machine)
        compiled = {m.name for m in parse_machine_list(_query(qemu, "-M",
                                                              "help"))}
        assert not compiled & set(kits.kits())


@pytest.mark.qemu
def test_engines_have_every_chip_a_kit_names(kit_qemu):
    for name, board in kits.kits().items():
        target = machine_target(name)
        qemu, machines = kit_qemu(name)
        if board["kit"].get("engine") == "renode":
            # Renode only (no pp-qemu model of the chip): QEMU lists no such
            # machine, Renode generates the board
            from tools.pp_renode.mips import MIPS_DEVICES
            assert name not in machines
            assert board["device"] in MIPS_DEVICES, name
            continue
        assert name in machines
        assert f"{board['device']}-soc" in list_chips(qemu, target), name


@pytest.mark.qemu
def test_a_board_the_engine_has_never_seen(tmp_path, monkeypatch, qemu_path):
    elf = hello_of("atsamd21-xpro")
    custom_board(tmp_path, monkeypatch, "atsamd21-xpro")
    assert "my-board" in {m.name for m in list_machines(qemu_path)}
    result = run(RunOptions(elf, machine="my-board", timeout_s=30))
    assert result.status == "exit", result.qemu_stderr_tail + result.uart
    assert result.exit_code == 0
    assert result.machine == "my-board"
    assert result.uart.rstrip().endswith("PP:EXIT 0")


def test_a_kit_on_another_folder_wins_over_ours(tmp_path, monkeypatch):
    custom_board(tmp_path, monkeypatch, "atsamd21-xpro",
                 machine="samd21-xpro", vcom=5)
    assert "vcom=5" in kits.expand("samd21-xpro")
    monkeypatch.delenv("PP_BOARDS")
    assert "vcom=3" in kits.expand("samd21-xpro")


@pytest.mark.qemu
def test_the_avr_side_too(tmp_path, monkeypatch, kit_qemu):
    elf = ROOT / "firmware/avr-hello/build/attiny817_xpro/hello.elf"
    if not elf.is_file():
        pytest.skip(f"{elf} not built")
    custom_board(tmp_path, monkeypatch, "attiny817-xpro", machine="my-avr")
    qemu, machines = kit_qemu("my-avr")
    assert "my-avr" in machines
    result = run(RunOptions(elf, machine="my-avr", qemu=qemu, timeout_s=30))
    assert result.status == "exit", result.qemu_stderr_tail + result.uart
    assert result.exit_code == 0


@pytest.mark.qemu
def test_the_console_goes_where_the_file_says(tmp_path, monkeypatch, qemu_path):
    elf = hello_of("atsamd21-xpro")
    custom_board(tmp_path, monkeypatch, "atsamd21-xpro", vcom=0)
    result = run(RunOptions(elf, machine="my-board", timeout_s=4))
    assert "PP:EXIT" not in result.uart


@pytest.mark.qemu
def test_the_led_is_where_the_file_says(tmp_path, monkeypatch, qemu_path):
    elf = hello_of("atsamd21-xpro")
    board = custom_board(tmp_path, monkeypatch, "atsamd21-xpro")
    trace = ["led_change_intensity"]

    def changes():
        result = run(RunOptions(elf, machine="my-board", timeout_s=30,
                                trace=trace))
        assert result.exit_code == 0, result.uart
        return result.trace["events"].get(trace[0], 0)

    assert board["leds"][0]["pin"] == "PB30"
    assert changes() >= 6
    board["leds"][0]["pin"] = "PB29"
    (tmp_path / "my-board" / "board.json").write_text(json.dumps(board),
                                                      "utf-8")
    kits._read.cache_clear()
    assert changes() == 0


def failing_run(elf, qemu):
    return run(RunOptions(elf, machine="my-board", qemu=qemu, timeout_s=10))


@pytest.mark.qemu
def test_a_chip_the_engine_lacks_says_so(tmp_path, monkeypatch, qemu_path):
    elf = hello_of("atsamd21-xpro")
    custom_board(tmp_path, monkeypatch, "atsamd21-xpro",
                 device="pic32xx9999")
    result = failing_run(elf, qemu_path)
    assert result.exit_code != 0
    assert 'needs the chip "pic32xx9999-soc"' in result.qemu_stderr_tail


@pytest.mark.qemu
def test_a_fact_the_engine_does_not_know_is_refused(tmp_path, monkeypatch,
                                                    qemu_path):
    """A kit made for a newer engine fails loudly on an older one: no fact is
    silently dropped."""
    elf = hello_of("atsamd21-xpro")
    custom_board(tmp_path, monkeypatch, "atsamd21-xpro",
                 flux_capacitor="on")
    result = failing_run(elf, qemu_path)
    assert result.exit_code != 0
    assert "flux-capacitor" in result.qemu_stderr_tail


@pytest.mark.qemu
def test_a_pad_that_is_no_pad_says_so(tmp_path, monkeypatch, qemu_path):
    elf = hello_of("atsamd21-xpro")
    board = custom_board(tmp_path, monkeypatch, "atsamd21-xpro")
    board["leds"][0]["pin"] = "PA99"
    (tmp_path / "my-board" / "board.json").write_text(json.dumps(board),
                                                      "utf-8")
    kits._read.cache_clear()
    result = failing_run(elf, qemu_path)
    assert result.exit_code != 0
    assert "led0-pad=PA99 is not a pad" in result.qemu_stderr_tail


@pytest.mark.qemu
def test_generic_machine_without_facts_explains_itself(qemu_path):
    with pytest.raises(RuntimeError, match="needs its facts"):
        _query(qemu_path, "-display", "none", "-M", "mchp-kit")


def test_find_qemu_is_not_needed_to_read_kits(monkeypatch):
    monkeypatch.setenv("PP_QEMU", "Z:/nowhere/qemu")
    with pytest.raises(Exception):
        find_qemu()
    assert kits.find("samd21-xpro")["device"] == "atsamd21j18a"


def test_a_renode_only_kit_is_left_to_renode(monkeypatch):
    """A kit pp-qemu has no model of (kit "engine": "renode", the PIC32MM
    Curiosity) is not one of QEMU's sweeps or sleeps: QEMU has no machine
    for it ("Property 'pic32m-kit-machine.sosc-hz' not found"). Renode's
    sweep and sleep (tools/pp_accept/renode_kits.py) take it."""
    from tools.pp_accept import renode_kits, sweep, tiny
    only = {k for k, b in sweep.boards().items() if kits.renode_only(b)}
    assert "dm320101" in only
    assert not kits.renode_only(kits.find("samd21-xpro"))
    swept, slept = [], []
    monkeypatch.setattr(sweep, "sweep_board",
                        lambda key, *a: swept.append(key) or [])
    monkeypatch.setattr(tiny, "still_running",
                        lambda board, hello: slept.append(board["id"]))
    sweep.run(writes=0, jobs=1, kinds=("reset",))
    tiny.every_kit(jobs=1)
    assert swept and not only & set(swept)
    assert slept and not only & set(slept)
    assert only <= set(renode_kits.renode_boards())


def test_a_kit_without_art_gets_a_plain_board(tmp_path):
    """new_board's picture for a kit whose art is not made yet: a PNG of
    the board's size, which the page can put the LED and switch on."""
    import struct
    new_board.placeholder_art(tmp_path / "top.png", [1600, 1000])
    data = (tmp_path / "top.png").read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    assert struct.unpack(">II", data[16:24]) == (1600, 1000)
