# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Verify on-demand Microchip DFP index & clean-room auto-fetch behavior."""

from __future__ import annotations

import json
import os
from pathlib import Path

from tools.pp_renode import atdf_cache, dfp_autofetch, edc_cache


def test_dfp_index_covers_active_fleet():
    idx = dfp_autofetch.load_index()
    assert len(idx["packs"]) >= 130
    assert len(idx["atdf_devices"]) >= 1300
    assert len(idx["edc_devices"]) >= 3800
    # Representative parts across distinct Microchip architectures
    assert idx["atdf_devices"]["dspic33ak128mc106"] == "dsPIC33AK-MC_DFP"
    assert idx["atdf_devices"]["atxmega128a1u"] == "XMEGAA_DFP"
    assert idx["edc_devices"]["dspic30f4011"] == "dsPIC30F_DFP"
    assert idx["edc_devices"]["pic18f47q84"] == "PIC18F-Q_DFP"
    for meta in idx["packs"].values():
        assert meta["url"].startswith("https://packs.download.microchip.com/")
        assert meta["url"].endswith(".atpack")


def test_offline_guard_respects_pp_no_auto_fetch(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("PP_MCHP_PACKS", str(tmp_path / "empty_packs"))
    monkeypatch.setenv("PP_DEVICE_CACHE", str(tmp_path / "empty_cache"))
    monkeypatch.setenv("PP_NO_AUTO_FETCH", "1")
    atdf_cache._atdf_index_for.cache_clear()
    edc_cache._raw_edc_index_for.cache_clear()
    edc_cache._edc_catalog_for.cache_clear()

    assert not dfp_autofetch.auto_fetch_enabled()
    assert atdf_cache.find_atdf("dspic33ak128mc106") is None
    assert edc_cache.find_edc("dspic30f4011") is None
