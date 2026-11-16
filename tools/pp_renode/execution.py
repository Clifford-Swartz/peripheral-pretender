# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Explicit, bounded headless execution settings and runtime attestation."""
import re

LIMITS = {"mips": (1, 10000), "max_block_size": (1, 2047)}
PROPERTIES = {"mips": "PerformanceInMips", "max_block_size": "MaximumBlockSize"}


def settings(mips=None, max_block_size=None):
    result = {}
    for key, value in (("mips", mips), ("max_block_size", max_block_size)):
        if value is None:
            continue
        low, high = LIMITS[key]
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f"Renode {key} must be an integer {low}..{high}")
        result[key] = value
    return result


def profile(value):
    if not isinstance(value, dict) or set(value) != set(LIMITS):
        raise ValueError("Renode execution requires exactly mips and max_block_size")
    result = settings(**value)
    if len(result) != 2:
        raise ValueError("Renode execution requires integer mips and max_block_size")
    return result


def commands(mips=None, max_block_size=None):
    return [f"cpu {PROPERTIES[key]} {value}" for key, value in settings(mips, max_block_size).items()]


def observe(host, requested):
    actual = {}
    for key, prop in PROPERTIES.items():
        response = host.execute("cpu " + prop).strip()
        if not re.fullmatch(r"(?:0x[0-9a-fA-F]+|[0-9]+)", response):
            raise ValueError(f"Cannot attest Renode {prop}: {response[-256:]}")
        actual[key] = int(response, 0) if response.startswith("0x") else int(response)
        if actual[key] <= 0 or key in requested and actual[key] != requested[key]:
            raise ValueError(f"Renode execution setting {key} differs from the requested value")
    return actual
