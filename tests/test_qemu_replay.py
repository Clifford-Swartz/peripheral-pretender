# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""qemu/setup.sh recreates pp-qemu from QEMU v11.1.2 and qemu/patches/
byte for byte. Some fork files have CRLF line endings, so the patches carry
CRs: git am drops them unless told --keep-cr, and the replayed sources then
differ from the fork's (five files did, 2026-11-10).

The full replay (a clone and 130-odd patches, a few minutes) runs with
PP_QEMU_REPLAY=1: scripts/check_qemu_replay.py, against $PP_QEMU_SRC."""

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PATCHES = ROOT / "qemu" / "patches"


def _am_line() -> str:
    text = (ROOT / "qemu" / "setup.sh").read_text(encoding="utf-8")
    m = re.search(r"\bam\b[^\n]*qemu/patches/\*\.patch", text)
    assert m, "setup.sh no longer applies qemu/patches with git am"
    return m.group(0)


def test_setup_keeps_the_crs_the_patches_carry():
    with_cr = [p.name for p in sorted(PATCHES.glob("*.patch"))
               if b"\r" in p.read_bytes()]
    if with_cr:
        assert "--keep-cr" in _am_line(), \
            f"{len(with_cr)} patches carry CRs ({with_cr[0]} ...)"


def test_patches_are_checked_out_byte_for_byte():
    """git am must get the patches as committed (.gitattributes: -text);
    a converted checkout adds CRs that --keep-cr would then apply."""
    r = subprocess.run(["git", "-C", str(ROOT), "ls-files", "--eol", "--",
                        "qemu/patches"], capture_output=True, text=True)
    if r.returncode or not r.stdout:
        pytest.skip("not a git checkout")
    bad = []
    for line in r.stdout.splitlines():
        fields, path = line.split("\t", 1)
        i, w, attr = fields.split()[:3]
        if w != "w/" and i[2:] != w[2:]:
            bad.append(f"{path} ({i} {w})")
        assert attr == "attr/-text", f"{path}: {attr}"
    assert not bad, bad


@pytest.mark.skipif(os.environ.get("PP_QEMU_REPLAY") != "1",
                    reason="the full replay runs with PP_QEMU_REPLAY=1")
def test_replay_equals_the_fork(tmp_path):
    r = subprocess.run([sys.executable,
                        str(ROOT / "scripts" / "check_qemu_replay.py"),
                        "--out", str(tmp_path), "--strict"],
                       capture_output=True, text=True, errors="replace")
    report = [ln for ln in r.stdout.splitlines() if ln.startswith(
        ("[replay]", "    "))]
    assert r.returncode == 0, "\n".join(report) + r.stderr[-2000:]
