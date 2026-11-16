# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""The bench tests' own board.

The instrument drivers' tests are about the instruments: they drive rails
and pins at whatever their bench file's limits allow (3.3 V on rail:3V3, a
second rail at 5 V, a source at 15 V). A real kit's board.json "power"
block would refuse that, as it should (the AVR64EA48 Nano Base's 3V3 is
its regulator's output). Those tests name "bench-test" instead
(tests/bench/boards/bench-test): the AVR64EA48's pads, and no power block,
so only the bench file's limits apply. tests/bench/test_power.py tests the
real boards' limits."""

import os
from pathlib import Path

import pytest

BOARDS = Path(__file__).resolve().parent / "boards"
TEST_BOARD = "bench-test"


@pytest.fixture
def bench_test_board(monkeypatch):
    """Put tests/bench/boards on $PP_BOARDS, so "bench-test" is a board."""
    old = os.environ.get("PP_BOARDS", "")
    monkeypatch.setenv("PP_BOARDS", os.pathsep.join(
        [str(BOARDS)] + ([old] if old else [])))
    return TEST_BOARD
