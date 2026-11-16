# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Make a board from this (docs/design/product-board.md): a prototype with
Clicks becomes a board that starts from the chip. The owner's example: the
PIC32CM MC00 Curiosity Pro with an OLED C Click on EXT1 and a Rotary R
Click on EXT2 (template "mc00-rotary-oled"), running rotary_oledc_angle.

The two Click records, the conversion (what is taken, what is left out and
why, every net on the pad the firmware uses), the level-translator rule on
the Rotary R's real 74LVC1T45s, and the twin running the product design
with the same firmware and showing the same things.
"""
import asyncio
import json
import re
from collections import Counter
from pathlib import Path

import pytest

from tools import store
from tools.pp_web import bench, product, server
from tools.pp_web.server import ADAPTERS, App

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "examples/mplab/rotary_oledc_angle/firmware"
ELF = EXAMPLE / ("pic32cm_mc00_curiosity_pro.X/dist/pic32cm_mc00_curiosity_pro"
                 "/production/pic32cm_mc00_curiosity_pro.X.production.elf")
CLICKS = {"ext1": "oledc", "ext2": "rotaryr"}


def prototype():
    return json.loads((store.board("ev15n46a") / "board.json")
                      .read_text(encoding="utf-8"))


def convert(**kw):
    return product.convert(prototype(), CLICKS, ADAPTERS, **kw)


def graph(made):
    """The made design's bench as nets: {end: the set of ends on its net}"""
    chip = json.loads((store.board(made["board"]) / "board.json")
                      .read_text(encoding="utf-8"))
    b = bench.Bench(made["bench"], holes=bench.header_holes(chip))
    nets = {}
    for end in b.ends.up:
        nets.setdefault(b.ends.find(end), set()).add(end)
    return {end: ends for ends in nets.values() for end in ends}


def load(tmp_path, monkeypatch, tid):
    async def start(twin, elf=None):
        twin.elf = elf
    monkeypatch.setattr(server.Twin, "start", start)
    app = App(None, None, workspace=tmp_path / "workspace.json")
    asyncio.run(app.apply_template(tid))
    return app


# -- the records -----------------------------------------------------------

def test_the_two_click_records_pass_the_check():
    records = product.click_records()
    assert {"oledc", "rotaryr"} <= set(records)
    for cid in ("oledc", "rotaryr"):
        record = records[cid]
        assert product.check(record) == [], cid
        kinds = Counter(d["kind"] for d in record["documents"].values())
        assert kinds["datasheet"] >= 3 and kinds["schematic"] >= 1
        for name, doc in record["documents"].items():
            assert doc["url"].startswith("https://") and doc["revision"]
            if doc["kind"] != "cad":
                if "sha256" in doc:
                    assert re.fullmatch(r"[0-9a-f]{64}", doc["sha256"]), name
                else:
                    # Explicitly reviewed web documents need not pretend
                    # to have a hash for PDF bytes never archived locally.
                    review = doc["verification"]
                    assert review["method"] == "recorded-datasheet-review"
                    assert review["sha256_status"]
                    evidence = json.loads((ROOT / review["evidence"]).read_text(encoding="utf8"))
                    assert doc["url"] in {evidence["diode"]["source"], evidence["bead"]["source"]}
        sheets = [d for d, doc in record["documents"].items()
                  if doc["kind"] == "datasheet"]
        for part in record["parts"]:
            assert part["tag"] in product.TAGS and part["role"]
            if part["tag"] == "convenience" or "needed_when" in part:
                assert part["reason"], part["id"]
            if part["tag"] == "function" and part["type"] != "led":
                # What the Click is for is described by its maker
                assert any(d in part["source"] for d in sheets), part["id"]
            if part["type"] in bench.PACKAGED:
                # Every pin of a packaged part is on a net or said open
                assert set(part["pins"]) | set(part.get("not_connected", [])) \
                    == set(bench.PARTS[part["type"]]["terminals"])
        for net in record["nets"].values():
            assert net["source"] and net["what"]


def test_what_each_record_holds():
    """The parts by tag, as read from the schematics: OLED C v102 (no
    ClickID) and Rotary R v100."""
    oled, rotary = (product.click_records()[c] for c in ("oledc", "rotaryr"))
    assert Counter(p["tag"] for p in oled["parts"]) == \
        {"function": 1, "support": 21, "convenience": 3}
    assert Counter(p["tag"] for p in rotary["parts"]) == \
        {"function": 19, "support": 32, "convenience": 6}
    by = {p["id"]: p for p in oled["parts"]}
    # The module's own application circuit (PSP27801 A01, 8.2)
    assert by["oled1"]["type"] == "psp27801"
    assert by["oled1"]["not_connected"] == ["1", "16"]      # NC, D2 open
    assert [by[c]["value"]["farads"] for c in ("c6", "c7", "c8")] == [1e-06] * 3
    assert [by[c]["value"]["farads"] for c in ("c4", "c5")] == [4.7e-06] * 2
    assert by["r5"]["value"]["ohms"] == 1e6
    # The specification's 50 ohm, not a schematic's 51: and it says so
    assert by["r6"]["value"]["ohms"] == 50.0 and "51 Ohms" in by["r6"]["difference"]
    # The boost converter's divider gives the panel's 15 V (SLVS413L eq. 5)
    upper = by["r1"]["value"]["ohms"] + by["r2"]["value"]["ohms"]
    vout = 1.233 * (1 + upper / by["r3"]["value"]["ohms"])
    low, high = oled["nets"]["vcc_15v"]["limits_v"]
    assert low <= vout <= high and round(vout, 2) == 15.07
    # Prototype selections and reviewed ratings preserve their provenance;
    # an RF impedance is not silently substituted for DC resistance.
    assert by["fp1"]["mpn"] == "BLM21PG221SN1D"
    assert "value" not in by["fp1"] and by["fp1"]["spec"]["dcr_ohms_max"] == 0.045
    assert by["fp1"]["difference"] and "hardware" in by["fp1"]["difference"]
    assert by["d1"]["mpn"] == "PMEG3010ER,115" and "hardware" in by["d1"]["note"]
    by = {p["id"]: p for p in rotary["parts"]}
    assert by["u1"]["mpn"] == "EC12D1564402"
    assert by["u1"]["pins"] == {"A": "enc_a_t", "B": "enc_b_t", "C": "gnd",
                                "D": "int", "E": "vcc"}
    # Two registers in a chain, sixteen LEDs each behind 220 ohm
    assert by["u2"]["pins"]["9"] == by["u3"]["pins"]["14"] == "q7s"
    assert by["u2"]["pins"]["14"] == "mosi" and by["u3"]["pins"]["9"] == "miso"
    assert [by[f"r{n}"]["value"]["ohms"] for n in range(1, 17)] == [220.0] * 16
    assert all(by[f"led{n}"]["pins"] == {"a": f"led{n}", "k": "gnd"} and
               by[f"r{n}"]["pins"] == {"a": f"q{n}", "b": f"led{n}"}
               for n in range(1, 17))
    # The two translators, and what exists only for them, are conditional
    conditional = sorted(p["id"] for p in rotary["parts"] if "needed_when" in p)
    assert conditional == ["c3", "c4", "c5", "c6", "r24", "r25", "u4", "u5"]
    assert all(by[p]["needed_when"] == {"rails_differ": ["5v", "vcc"]}
               for p in conditional)
    assert by["u5"]["when_left_out"] == {"join": [["enc_a", "pwm"]]}
    assert rotary["nets"]["vcc"]["select"] == {
        "from": ["3v3", "5v"], "by": "pwr_sel", "fitted": "3v3"}


# -- the conversion --------------------------------------------------------

def test_the_template_becomes_a_board_that_starts_from_the_chip():
    made = convert()
    info, parts = made["design"], made["bench"]["parts"]
    assert made["board"] == "chip-pic32cm1216mc00048-tqfp48"
    # 15 parts of the chip's checklist, 22 of the OLED C, 43 of the Rotary R
    assert len(parts) == 80 and info["pending"] == []
    assert len({p["id"] for p in parts}) == 80
    assert Counter(p["type"] for p in parts) == {
        "resistor": 31, "capacitor": 21, "led": 16, "ferrite_bead": 2,
        "sn74hc595_d": 2, "button": 1, "cortex_debug_10": 1, "psp27801": 1,
        "rb480k": 1, "tps61041_dbv": 1, "inductor": 1, "diode": 1,
        "ec12d_switch": 1}
    taken = Counter((r["circuit"], r["tag"]) for r in info["carried"]
                    if r["take"])
    assert taken == {("ext1", "function"): 1, ("ext1", "support"): 21,
                     ("ext2", "function"): 19, ("ext2", "support"): 24}
    # Left out, each with its reason: the convenience parts ...
    out = {(r["circuit"], r["was"]): r["reason"] for r in info["carried"]
           if not r["take"]}
    assert len(out) == 17 and all(out.values())
    for where in (("ext1", "PWR1"), ("ext1", "R4"), ("ext1", "MIKROBUS"),
                  ("ext2", "PWR"), ("ext2", "R17"), ("ext2", "MIKROBUS"),
                  ("ext2", "PWR SEL."), ("ext2", "R22"), ("ext2", "R23")):
        assert out[where].startswith("left out: ")
    assert "shows that the Click board has power" in out[("ext1", "PWR1")]
    assert "a product board has its rail by design" in out[("ext2", "PWR SEL.")]
    # ... and what the design does not need: on one 3.3 V rail the
    # Rotary R's two level translators, their capacitors and pull-downs
    for was in ("U4", "U5", "C3", "C4", "C5", "C6", "R24", "R25"):
        assert "5v and vcc are both on 3V3" in out[("ext2", was)]
    assert "translates encoder output A" in out[("ext2", "U5")]
    # What was assumed is written down: the rail, and why 3.3 V serves
    said = " ".join(info["decisions"])
    assert "The MCU rail is 3.3 V" in said
    assert "5v (the socket's +5V) is on the MCU's 3.3 V rail" in said
    assert "works from 1.65 V to 5 V" in said
    assert info["problems"] == []
    # The earlier unknown bead/diode entries have been reviewed. Their
    # hardware-validation caveats remain attached to the actual parts.
    assert not any("FP1" in g and "value is not known" in g for g in info["gaps"])
    assert any("hardware" in part.get("note", "") for part in info["parts"].values())
    # The dev board's own parts are offered, not placed
    assert {p["id"]: p["pad"] for p in info["board_parts"]}["LED0"] == "PA24"
    assert not any(p["kept"] for p in info["board_parts"])
    assert info["from"] == {"board": "ev15n46a", "name": prototype()["name"],
                            "clicks": CLICKS}
    # Every part says its role, its source and where it came from
    for part in parts:
        note = info["parts"][part["id"]]
        assert note["role"] and note["source"]
    assert info["parts"]["DS1"]["was"] == "OLED1"
    assert info["parts"]["DS1"]["circuit"] == "ext1"


def firmware_pins():
    """The pads rotary_oledc_angle's main.c uses, from its own #defines:
    {name: pad}."""
    text = (EXAMPLE / "src/main.c").read_text(encoding="utf-8")
    pins = dict(re.findall(r"#define\s+(\w+_PIN)\s+\d+U\s+/\*\s*(P[AB]\d\d)",
                           text))
    assert len(pins) == 9, pins
    return pins


def test_every_net_is_on_the_pad_the_firmware_uses():
    """Click pin, header pin, MCU pad, package pin: the product's nets
    reach the pins of the pads the firmware drives and reads."""
    made = convert()
    info, nets = made["design"], graph(made)
    chip = json.loads((store.board(made["board"]) / "board.json")
                      .read_text(encoding="utf-8"))
    number = {p["pad"]: p["number"] for p in chip["package"]["pins"]}
    fw = firmware_pins()
    # What each firmware pin is for, as the part terminal it must reach
    # (the records' pins: SSD1351 and 74HC595 names from their data sheets)
    ref = {c: info["circuits"][c]["parts"] for c in CLICKS}
    oled, u1 = ref["ext1"]["oled1"], ref["ext1"]["u1"]
    enc, u2, u3 = (ref["ext2"][p] for p in ("u1", "u2", "u3"))
    want = {
        "OLED_CS_PIN": f"{oled}.9", "OLED_DC_PIN": f"{oled}.8",
        "OLED_RST_PIN": f"{oled}.7", "OLED_EN_PIN": f"{u1}.4",
        "ENC_A_PIN": f"{enc}.A", "ENC_B_PIN": f"{enc}.B",
        "ENC_SW_PIN": f"{enc}.D", "RING_LATCH_PIN": f"{u2}.12",
        "RING_MR_PIN": f"{u2}.10"}
    assert set(want) == set(fw)
    for name, terminal in want.items():
        pad = fw[name]
        assert f"hole:U.{number[pad]}" in nets[terminal], (name, pad)
        assert f"pin:{pad}" in nets[terminal]
    # The SPI the two share: SERCOM1 on PA16 (MISO), PA18 (MOSI), PA19 (SCK)
    for terminal, pad in ((f"{oled}.14", "PA19"), (f"{u2}.11", "PA19"),
                          (f"{u3}.11", "PA19"), (f"{oled}.15", "PA18"),
                          (f"{u2}.14", "PA18"), (f"{u3}.9", "PA16")):
        assert f"pin:{pad}" in nets[terminal], terminal
    # The table of what went where says the same, with the header pin
    rows = {(r["circuit"], r["role"]): r for r in info["nets"]}
    assert rows[("ext1", "cs")] == {
        "circuit": "ext1", "role": "cs", "net": "cs", "header": "EXT1.15",
        "pad": "PA17", "pin": "26"}
    assert rows[("ext2", "pwm")]["header"] == "EXT2.7"
    assert {(c, r): row["pad"] for (c, r), row in rows.items()} == {
        ("ext1", "an"): "PB08", ("ext1", "rst"): "PA20",
        ("ext1", "cs"): "PA17", ("ext1", "sck"): "PA19",
        ("ext1", "mosi"): "PA18", ("ext1", "pwm"): "PB10",
        ("ext1", "int"): "PB02", ("ext2", "an"): "PA08",
        ("ext2", "rst"): "PA10", ("ext2", "cs"): "PA15",
        ("ext2", "sck"): "PA19", ("ext2", "miso"): "PA16",
        ("ext2", "mosi"): "PA18", ("ext2", "pwm"): "PB22",
        ("ext2", "int"): "PA28"}
    # Supplies: the module's VCI and VDDIO and the registers' VCC on the
    # rail, grounds on ground, the panel's 15 V on neither
    for terminal in (f"{oled}.4", f"{oled}.31", f"{u2}.16", f"{enc}.E"):
        assert "rail:3V3" in nets[terminal]
    for terminal in (f"{oled}.34", f"{u2}.8", f"{u2}.13", f"{enc}.C"):
        assert "rail:GND" in nets[terminal]
    assert not {"rail:3V3", "rail:GND", "rail:5V"} & nets[f"{oled}.33"]
    assert f"{oled}.3" in nets[f"{oled}.33"]
    # Without its translator the encoder's output, pull-up and capacitor
    # are one net with the pad; the 0 ohm link is gone too
    a = nets[f"{enc}.A"]
    assert len([e for e in a if "." in e and not e.startswith("hole:")]) == 3
    assert not [p for p in made["bench"]["parts"]
                if p["type"] == "sn74lvc1t45_dbv"]


def test_a_level_translator_stays_when_its_rails_differ():
    """The Rotary R's 74LVC1T45s: left out on one rail, kept, with the
    reason, on a product that keeps a 5 V rail for the encoder."""
    made = convert(rails={"5v": "5V"})
    info, nets = made["design"], graph(made)
    rows = {r["was"]: r for r in info["carried"] if r["circuit"] == "ext2"}
    for was in ("U4", "U5", "C3", "C4", "C5", "C6", "R24", "R25"):
        assert rows[was]["take"]
        assert "kept: 5v is on 5V, vcc on 3V3" in rows[was]["reason"]
    assert len(made["bench"]["parts"]) == 88
    assert "the product was given that rail" in " ".join(info["decisions"])
    # The translator is between the encoder and the pad again: A side on
    # 5 V with the pull-up, B side on PB22
    u5 = rows["U5"]["ref"]
    enc = info["circuits"]["ext2"]["parts"]["u1"]
    assert f"{u5}.3" in nets[f"{enc}.A"] and "pin:PB22" not in nets[f"{enc}.A"]
    assert "pin:PB22" in nets[f"{u5}.4"]
    assert "rail:5V" in nets[f"{u5}.1"] and "rail:3V3" in nets[f"{u5}.6"]
    # The twin's model goes on the translator's output
    assert info["circuits"]["ext2"]["terminals"]["pwm"] == f"{u5}.4"
    # A part can be kept or dropped by choice, and the choice is recorded
    made = convert(overrides={"ext2": {"pwr": True, "r17": True},
                              "ext1": {"r7": False}})
    rows = {(r["circuit"], r["was"]): r for r in made["design"]["carried"]}
    assert rows[("ext2", "PWR")]["reason"].startswith("kept by choice")
    assert rows[("ext1", "R7")]["reason"].startswith("left out by choice")
    assert len(made["bench"]["parts"]) == 81


def test_a_rail_outside_a_parts_limits_is_a_problem():
    """The OLED module's logic supply is 2.4 V to 3.5 V (PSP27801 A01
    6.1): a 5 V MCU rail is refused in so many words."""
    made = convert(vdd_mv=5000)
    problems = made["design"]["problems"]
    assert any("OLED C Click: 3v3 is on 3V3 at 5 V, outside its 2.4 V to "
               "3.5 V" in p for p in problems), problems
    assert convert()["design"]["problems"] == []


def test_it_is_refused_while_a_record_is_missing():
    with pytest.raises(ValueError, match="no functional-circuit record for "
                                         "the Thermo 8 Click"):
        product.convert(prototype(), {"ext1": "thermo8"}, ADAPTERS)
    jh = json.loads((store.board("ev81x90a") / "board.json")
                    .read_text(encoding="utf-8"))
    with pytest.raises(ValueError, match="no support-circuit record"):
        product.convert(jh, {}, ADAPTERS)
    assert product.missing(prototype(), CLICKS) == []


# -- what the bench learned for it -----------------------------------------

def test_the_bench_holds_a_bead_and_packaged_parts():
    """A ferrite bead conducts at DC; a packaged part has its maker's pins
    and loads nothing, so a pad wired only to an IC pin is left alone."""
    assert bench.PARTS["ferrite_bead"]["terminals"] == ["a", "b"]
    lib = bench.PARTS["sn74hc595_d"]
    assert lib["terminals"] == [str(n) for n in range(1, 17)]
    assert lib["pin_names"]["14"] == "SER" and lib["packaged"] == "ic"
    b = bench.Bench({"parts": [
        {"id": "FB1", "type": "ferrite_bead"},
        {"id": "R1", "type": "resistor", "ohms": 1000.0},
        {"id": "U1", "type": "sn74hc595_d"}],
        "wires": [["FB1.a", "rail:3V3"], ["FB1.b", "R1.a"],
                  ["R1.b", "rail:GND"], ["U1.14", "pin:PA18"],
                  ["U1.10", "pin:PA10"], ["R1.a", "pin:PA10"]]})
    res = b.solve({"PA18": bench.Pad(), "PA10": bench.Pad()})
    # 3.3 V through the bead's 0.1 ohm into 1 kohm: all but 0.3 mV
    assert res.nets["R1.a"] == pytest.approx(3.3, abs=0.001)
    assert res.inputs == {"PA10": 1}            # PA18: only an IC's pin
    # A pad a Click's model drives reads the model, not its pull-up
    b.model_pads = {"PA10"}
    assert b.solve({"PA10": bench.Pad()}).inputs == {}


def test_a_capacitor_runs_in_ngspice_only_where_it_can_be_seen():
    def dynamic(parts, wires, model=()):
        b = bench.Bench({"parts": parts, "wires": wires})
        b.model_pads = set(model)
        return b.dynamic

    cap = {"id": "C1", "type": "capacitor"}
    res = {"id": "R1", "type": "resistor"}
    # Decoupling, rail to ground: nothing reads it
    assert not dynamic([cap], [["C1.a", "rail:3V3"], ["C1.b", "rail:GND"]])
    # An RC on a pad: the pad reads it charge
    rc = [["R1.a", "pin:PA02"], ["R1.b", "C1.a"], ["C1.b", "rail:GND"],
          ["C1.a", "pin:PA03"]]
    assert dynamic([cap, res], rc)
    # ... unless a Click's model owns those pads (an encoder's filter)
    assert not dynamic([cap, res], rc, model={"PA02", "PA03"})
    # A filter on a net no pad is on, behind a button: nothing to see
    button = {"id": "SW1", "type": "button"}
    reset = [["R1.a", "rail:3V3"], ["R1.b", "C1.a"], ["C1.b", "rail:GND"],
             ["SW1.a", "C1.a"], ["SW1.b", "rail:GND"]]
    assert not dynamic([cap, res, button], reset)
    # The same with an LED across the capacitor: it fades, and that shows
    led = {"id": "D1", "type": "led"}
    assert dynamic([cap, res, button, led],
                   reset + [["D1.a", "C1.a"], ["D1.k", "rail:GND"]])
    # The whole product design has capacitors and none of them is seen
    made = convert()
    chip = json.loads((store.board(made["board"]) / "board.json")
                      .read_text(encoding="utf-8"))
    b = bench.Bench(made["bench"], holes=bench.header_holes(chip))
    assert sum(p["type"] == "capacitor" for p in b.data["parts"]) == 21
    b.model_pads = {"PB22", "PA08", "PA28", "PA16"}
    assert not b.dynamic


# -- on the workspace ------------------------------------------------------

def test_make_a_board_from_this_on_the_workspace(tmp_path, monkeypatch):
    """The PCB card's action: the workspace becomes the product design,
    with the same firmware, the prototype kept beside it, and each
    Click's model on the pads its circuit's nets reach."""
    app = load(tmp_path, monkeypatch, "mc00-rotary-oled")
    before = app.project_document()
    assert before["pcb_states"][before["components"][0]["id"]]["action"][
        "enabled"]
    firmware = app.twins[0].kept_elf
    assert not asyncio.run(app.request({"type": "make-board", "twin": "b1"}))
    doc = app.project_document()
    (twin,) = app.twins
    assert twin.board["id"] == "chip-pic32cm1216mc00048-tqfp48"
    assert twin.kept_elf == firmware and twin.clicks == {}
    assert doc["id"] != before["id"]
    design = doc["design"]
    assert design["from"]["project"] == before["id"]
    kept = json.loads(Path(design["from"]["workspace"]).read_text("utf-8"))
    assert kept["boards"][0]["type"] == "ev15n46a"
    assert kept["boards"][0]["clicks"]["ext2"]["id"] == "rotaryr"
    # 1 chip and 80 parts, none of them a prototype's
    assert len(doc["components"]) == 81
    assert not [s for s in doc["pcb_states"].values()
                if s["state"] == "prototype"]
    # The models: where the nets say
    assert app.wired_warnings == []
    assert {k: (w["id"], w["plugged"]) for k, w in app.wired.items()} == {
        "ext1": ("oledc", True), "ext2": ("rotaryr", True)}
    assert app.wired["ext1"]["pins"] == {
        "an": "PB08", "rst": "PA20", "cs": "PA17", "sck": "PA19",
        "mosi": "PA18", "pwm": "PB10", "int": "PB02"}
    assert app.wired["ext2"]["pins"] == {
        "an": "PA08", "rst": "PA10", "cs": "PA15", "sck": "PA19",
        "miso": "PA16", "mosi": "PA18", "pwm": "PB22", "int": "PA28"}
    assert app.wired["ext2"]["drives"] == ["an", "miso", "pwm", "int"]
    machine = app.machine()
    assert machine.startswith("pic32cm1216mc00048-chip,")
    assert "wired=ext1=oledc:an.PB08:cs.PA17:int.PB02:mosi.PA18:pwm.PB10:" \
        "rst.PA20:sck.PA19/ext2=rotaryr:" in machine
    # Move the OLED's chip select to another pad in the graph and the
    # model follows the net, not a remembered pin
    data = json.loads(json.dumps(app.bench.data))
    cs = f"{design['circuits']['ext1']['parts']['oled1']}.9"
    data["wires"] = [["hole:b1/U.20" if e == "hole:b1/U.26" else e
                      for e in w] if cs in w else w for w in data["wires"]]
    app.load_bench(data)
    assert app.wired["ext1"]["pins"]["cs"] == "PB11"        # pin 20
    # It survives a save, and it refuses what cannot be made
    app.save_workspace()
    again = App(None, None, workspace=tmp_path / "workspace.json")
    assert again.wired["ext2"]["pins"]["pwm"] == "PB22"
    assert again.project_document()["design"]["circuits"].keys() == \
        {"ext1", "ext2"}
    other = load(tmp_path / "other", monkeypatch, "mc00-thermo")
    error = asyncio.run(other.request({"type": "make-board"}))
    assert "no functional-circuit record for the Thermo 8 Click" in error
    assert other.twins[0].board["id"] == "ev15n46a"


def test_the_product_template_is_the_conversion_of_the_prototype(tmp_path,
                                                                monkeypatch):
    app = load(tmp_path, monkeypatch, "mc00-rotary-oled-board")
    doc = app.project_document()
    assert doc["design"]["from"]["template"] == "mc00-rotary-oled"
    assert len(doc["components"]) == 81
    by_ref = {c["ref"]: c for c in doc["components"]}
    # Circuit: the module's pins carry the maker's names, on named nets
    oled = by_ref["DS1"]
    assert oled["name"].startswith("PSP27801") and len(oled["pins"]) == 34
    assert [p["name"] for p in oled["pins"]][6:9] == ["RES#", "D/C#", "CS#"]
    nets = {n["name"]: n for n in doc["nets"]}
    assert {"EXT1.VCC_15V", "EXT1.VCOMH", "EXT1.FB", "EXT2.Q7S"} <= set(nets)
    assert {oled["pins"][2]["id"], oled["pins"][32]["id"]} <= \
        set(nets["EXT1.VCC_15V"]["pins"])
    # Each part says its role, its source and the Click it came from
    for c in doc["components"]:
        if c["kind"] == "part":
            assert c["design"]["role"] and c["design"]["source"]
    # The bead now has an explicit prototype selection. Conversion must
    # retain its selected specification and distinction from the OEM BOM.
    bead = next(p for p in product.click_records()["oledc"]["parts"]
                if p["id"] == "fp1")
    for key in ("mpn", "manufacturer", "spec", "difference"):
        assert by_ref["FB2"]["design"][key] == bead[key]
    assert by_ref["SW2"]["design"]["mpn"] == "EC12D1564402"
    # PCB: a footprint for what the view's library has, a state for all
    states = Counter(s["state"] for s in doc["pcb_states"].values())
    assert states["placed"] == 69 and states["no-footprint"] == 12
    assert doc["views"]["pcb"]["outline"][2][1] >= 70
    # The prototype's firmware, which ships once, with the prototype
    assert "firmware" not in next(t for t in server.TEMPLATES
                                  if t["id"] == "mc00-rotary-oled-board")
    assert app.twins[0].kept_elf == store.path(
        next(t for t in server.TEMPLATES
             if t["id"] == "mc00-rotary-oled")["firmware"]) or \
        not ELF.is_file()
    assert next(t for t in server.template_list()
                if t["id"] == "mc00-rotary-oled-board")["built"] == \
        ELF.is_file()


# -- on the twin -----------------------------------------------------------

async def observe(tid, tmp_path):
    """Run template @tid and take what its two Clicks (or their circuits)
    show: the OLED's picture and the LED ring at rest, after three detents
    clockwise, and after a push of the knob; and the UART's text."""
    app = App(None, None, workspace=tmp_path / f"{tid}.json")
    app.emit = lambda msg: None

    async def settle(key):
        last, same = None, 0
        for _ in range(100):
            await asyncio.sleep(0.1)
            now = app.session.click_state.get(key) if app.session else None
            same = same + 1 if now and now == last else 0
            last = now
            if same >= 6:
                break
        return last

    await app.apply_template(tid)
    twin, seen = app.twins[0], {"machine": app.twins[0].machine()}
    try:
        assert twin.session, "the twin did not start"
        for step in ("rest", "turned", "pushed"):
            if step == "turned":
                await app.control("ext2", "position", 3)
            elif step == "pushed":
                await app.control("ext2", "push", 1)
                await asyncio.sleep(0.4)
                await app.control("ext2", "push", 0)
            await asyncio.sleep(0.6)
            seen[step] = (await settle("ext1.frame"),
                          app.session.click_state.get("ext2.outputs"))
        seen["uart"] = twin.uart_log
        seen["parts"] = len(app.bench.data["parts"])
        seen["warnings"] = list(app.wired_warnings)
    finally:
        await twin.stop()
    return seen


def lit(frame):
    import base64
    raw = base64.b64decode(frame or "")
    return sum(1 for i in range(0, len(raw), 2) if raw[i] | raw[i + 1])


@pytest.mark.qemu
def test_the_twin_runs_the_product_design_like_the_prototype(
        qemu_path, qemu_machines, tmp_path):
    """The same ELF on the dev board with its Clicks and on the product
    board: the OLED shows the same picture, turning the encoder changes it
    the same way, the LED ring follows, the UART says the same."""
    if not {"pic32cm-mc00-cpro", "pic32cm1216mc00048-chip"} <= \
            set(qemu_machines):
        pytest.skip("QEMU build lacks the MC00 board or chip machine")
    if not ELF.is_file():
        pytest.skip("the rotary_oledc_angle example is not built")
    proto = asyncio.run(observe("mc00-rotary-oled", tmp_path))
    made = asyncio.run(observe("mc00-rotary-oled-board", tmp_path))
    # The prototype does what the example says ...
    assert "angle 0\r\nangle 12\r\nangle 24\r\nangle 36\r\nangle 0" in \
        proto["uart"]
    assert lit(proto["rest"][0]) > 100
    assert proto["rest"][0] != proto["turned"][0]
    assert proto["rest"][1] != proto["turned"][1]
    assert proto["pushed"] == proto["rest"]
    # ... and the product board, on the bare chip with the models on its
    # pads, does the same
    assert made["machine"].startswith("pic32cm1216mc00048-chip,")
    assert "wired=ext1=oledc:" in made["machine"]
    assert made["parts"] == 80 and proto["parts"] == 0
    assert made["warnings"] == []
    for step in ("rest", "turned", "pushed"):
        assert made[step][1] == proto[step][1], f"LED ring, {step}"
        assert made[step][0] == proto[step][0], f"OLED picture, {step}"
    assert made["uart"] == proto["uart"]
