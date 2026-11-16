# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The lab_* MCP tools over stdio, on the simulated bench
(playbooks/instruments/examples/sim-desk.yaml): describe, capture and
decode, a refused over-limit supply request, and arming that a person
approves or declines through MCP elicitation."""

import json

import anyio
import pytest
from mcp import ClientSession, types
from mcp.client.stdio import stdio_client

from test_mcp_server import PROJECT_ROOT, SESSION_TIMEOUT_S, field, server_params

pytest.importorskip("pyvisa_sim")
DESK = str(PROJECT_ROOT / "playbooks" / "instruments" / "examples" /
           "sim-desk.yaml")


def run(calls, answer=None):
    """[(tool, args)] in one session; @answer: the person's reply to an
    approval question (None: the client cannot ask)."""
    asked = []

    async def elicit(context, params):
        asked.append(params.message)
        return types.ElicitResult(action="accept",
                                  content={"approve": bool(answer)})

    async def session():
        with anyio.fail_after(SESSION_TIMEOUT_S):
            async with stdio_client(server_params()) as streams:
                kw = {"elicitation_callback": elicit} if answer is not None \
                    else {}
                async with ClientSession(*streams, **kw) as client:
                    await client.initialize()
                    return [await client.call_tool(name, args)
                            for name, args in calls]
    return anyio.run(session), asked


def data(result):
    sc = field(result, "structuredContent")
    if sc is not None:
        return sc.get("result", sc)
    return json.loads(result.content[0].text)


def test_describe_capture_decode_and_a_refused_supply():
    (desc, cap, dec, arm, over, inst), asked = run([
        ("lab_bench", {"bench": DESK}),
        ("lab_capture", {"bench": DESK, "nets": ["pin:PC0"],
                         "duration_s": 0.003}),
        ("lab_decode", {"bench": DESK, "protocol": "uart",
                        "lines": {"rx": "pin:PC0"},
                        "settings": {"baud": 114942.5}, "duration_s": 0.003}),
        ("lab_arm", {"bench": DESK, "net": "rail:VBUS_VIN"}),
        ("lab_supply", {"bench": DESK, "net": "rail:VBUS_VIN", "volts": 6.0,
                        "current_limit_a": 0.05}),
        ("lab_instruments", {}),
    ])
    d = data(desc)
    assert d["instruments"]["psu"]["identity"]["model"] == "E36103B"
    assert d["armed"] == [] and d["safety"]["approval"] == "arm"
    c = data(cap)
    assert c["nets"]["pin:PC0"]["edges_count"] > 10
    assert data(dec)["text"] == "PP:EXIT 0\r\n"
    # The client cannot ask the person: arming is refused, not approved
    assert arm.is_error and "no one to ask" in arm.content[0].text
    assert over.is_error
    assert {m["id"] for m in data(inst)["models"]} >= {"keysight-e36100b",
                                                       "rigol-ds1000z"}


def test_a_person_approves_arming_then_the_limit_still_holds():
    (arm, over, ok), asked = run([
        ("lab_arm", {"bench": DESK, "net": "rail:VBUS_VIN"}),
        ("lab_supply", {"bench": DESK, "net": "rail:VBUS_VIN", "volts": 6.0,
                        "current_limit_a": 0.05, "on": True}),
        ("lab_supply", {"bench": DESK, "net": "rail:VBUS_VIN", "volts": 5.0,
                        "current_limit_a": 0.05, "on": True}),
    ], answer=True)
    assert not arm.is_error and data(arm)["armed"] == ["rail:VBUS_VIN"]
    assert asked and "arm rail:VBUS_VIN" in asked[0]
    assert over.is_error and "outside 4.5..5.25 V" in over.content[0].text
    assert not ok.is_error and data(ok)["on"] is True


def test_a_person_declines():
    (arm,), asked = run([("lab_arm", {"bench": DESK, "net": "rail:VBUS_VIN"})],
                        answer=False)
    assert asked and arm.is_error and "declined" in arm.content[0].text
