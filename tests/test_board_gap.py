# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""tools/pp/board_gap.py: the pricing of target boards, and its backtest."""
import subprocess
from pathlib import Path

import pytest

from tools.pp import board_gap as G

ROOT = Path(__file__).resolve().parents[1]
ATDF = """<avr-tools-device-file><devices><device name="X"><peripherals>
<module name="SERCOM" id="U2201" version="9.9.9"><instance name="SERCOM0"/><instance name="SERCOM1"/></module>
<module name="TC" id="U2212" version="1.0.0"><instance name="TC0"/></module>
<module name="NVIC" id="SYSTEM_IP"><instance name="NVIC"/></module>
</peripherals></device></devices></avr-tools-device-file>"""
OVERLAYS = {("SERCOM", "U2201"): ["5.0.0"], ("TC", "U2249"): ["1.0.0"],
            ("PORT", "U2210"): ["1.0.0"], ("GCLK", "U2122"): ["1.0.0"]}


def test_chip_modules(tmp_path):
    f = tmp_path / "x.atdf"
    f.write_text(ATDF)
    assert G.chip_modules(f)[("SERCOM", "U2201", "9.9.9")] == 2


def test_classify():
    done, gaps = G.classify({("SERCOM", "U2201", "5.0.0"): 1,   # modelled
                             ("TC", "U2212", "1.0.0"): 1,       # another id
                             ("PORT", "U2210", "2.0.0"): 1,     # another version
                             ("SYSCTRL", "U2100", "1.0"): 1,    # new, firmware needs it
                             ("CAN", "U2003", "1.0"): 1,        # backlog, heavy
                             ("TRNG", "U2242", "1.0"): 1,       # backlog
                             ("NVIC", "", ""): 1}, OVERLAYS)    # ignored
    assert done == ["SERCOM"]
    assert {g[1]: g[0] for g in gaps} == {
        "TC": "variant", "PORT": "version", "SYSCTRL": "boot",
        "CAN": "heavy", "TRNG": "new"}


@pytest.mark.parametrize("device,family", [
    ("PIC32CM1216MC00032", "MC0"), ("PIC32CM1216MC00048", "MC0"),
    ("ATSAME54P20A", "ATSAME5"), ("ATSAME51J20A", "ATSAME5"),
    ("AVR128DA48", "AVRDA"), ("AVR64EA48", "AVREA")])
def test_family_of(device, family):
    assert G.family_of(device) == family


@pytest.mark.parametrize("device,why", [
    ("PIC18F57Q43", ""), ("PIC16F18446", ""), ("PIC16F15276", ""),
    ("PIC16F84A", "PIC"), ("PIC24FJ64GU205", ""),
    ("dsPIC33CK64MC105", ""), ("dsPIC33AK128MC106", "dsPIC33A"),
    ("PIC32MX470F512H", ""), ("PIC32MM0064GPL036", ""),
    ("PIC32MZ2064DAR176", "MIPS"), ("PIC32MK0512MCF100", "MIPS"),
    ("SAMA5D27", "MPU"), ("SAMA7G54", ""), ("SAM9X75D2G", ""),
    ("PIC32CM1216MC00048", ""), ("ATSAMD21J18A", ""),
    ("AVR128DA48", "")])
def test_blocked_family(device, why):
    assert G.blocked_family(device) == why


def _kit(kit, device, core="Cortex-M0+", gaps=()):
    return G.Kit(kit=kit, name=kit, device=device, core=core, gaps=list(gaps))


def test_plan_pays_each_ip_once():
    gap = ("variant", "GCLK", "U2102", 0.25)
    a = _kit("A", "ATSAMD21J18A", gaps=[gap])
    b = _kit("B", "ATSAMD21G17D", gaps=[gap])
    G.plan([a, b], known={"PIC32CM1216MC00048"})
    first = G.RATES["board"] + G.RATES["device"] + G.RATES["family"] + 0.25
    assert a.hours == pytest.approx(first)
    assert b.hours == pytest.approx(G.RATES["board"] + G.RATES["device"])


def test_plan_keeps_done_and_blocked_apart():
    done = _kit("D", "PIC32CM1216MC00048")
    done.status = "done"
    stuck = _kit("S", "PIC18F57Q43")
    stuck.blocked = "no target"
    live = _kit("L", "PIC32CM1216MC00032")
    kits = G.plan([stuck, live, done], known={"PIC32CM1216MC00048"})
    assert [k.kit for k in kits] == ["D", "L", "S"]
    assert (done.group, stuck.group) == (G.BENCH, G.STUCK)
    assert live.hours == pytest.approx(G.RATES["board"] + G.RATES["device"])


def test_backlog_counts_kits_once():
    gap = ("heavy", "CAN", "U2003", 2.5)
    kits = G.plan([_kit("A", "ATSAMC21J18A", gaps=[gap]),
                   _kit("B", "ATSAMC21N18A", gaps=[gap])], known=set())
    assert G.backlog(kits) == [("CAN", 2.5, ["A", "B"])]


def test_generation_covers_every_reachable_kit():
    for kit in G.load_kits():
        if not G.blocked_family(kit.device) and kit.status != "done":
            assert G.generation(kit.device) != kit.device, kit.kit


def _overlays_at(commit):
    out = subprocess.run(["git", "ls-tree", "--name-only", commit, "overlays/"],
                         cwd=ROOT, capture_output=True, text=True, check=True)
    return G.parse_overlays(
        subprocess.run(["git", "show", f"{commit}:{p}"], cwd=ROOT, capture_output=True,
                       encoding="utf-8", check=True).stdout
        for p in out.stdout.split() if p.endswith(".yaml"))


# What boards took, from the commits: first work to the board on the page
@pytest.mark.parametrize("device,before,core,known,measured,extra", [
    # first light 12:39 to the merge 14:21, on top of the avrxt CPU
    ("AVR64EA48", "9f7a5dd", "AVR8X", {"PIC32CM1216MC00048"}, 2.0, 0),
    # Phase 0 at 14:30 to the page at 20:01, USB and QSPI on top
    ("ATSAME51J20A", "9b65b64", "Cortex-M4", {"PIC32CM1216MC00048"}, 5.5,
     2 * G.RATES["heavy"]),
])
def test_backtest_rates(device, before, core, known, measured, extra):
    """Priced with the overlays of their day, the boards we did come out
    above what they took, by up to a factor of three: the hours are ceilings.
    (The AVR's clock start is its first commit, so its figure is a floor.)"""
    atdf = next(iter((Path.home() / ".mchp_packs").rglob(f"{device}.atdf")), None)
    if atdf is None:
        pytest.skip("device pack not installed")
    try:
        overlays = _overlays_at(before)
    except subprocess.CalledProcessError:
        pytest.skip("history not available")
    kit = _kit("K", device, core)
    kit.modelled, kit.gaps = G.classify(G.chip_modules(atdf), overlays)
    G.plan([kit], known=known)
    hours = kit.hours + extra
    print(device, hours, measured)
    assert measured <= hours <= measured * 3, hours
