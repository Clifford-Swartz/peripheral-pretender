# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Which INTFLAG bits drive each NVIC line of an instance with several.

SAM D5x/E5x, SAM L1x, PIC32CM Lx and the PIC32C parts give some instances
more than one NVIC line (SERCOMn_0..3, TCCn_OTHER/MC0.., ADC_OTHER/RESRDY).
The data sheets' interrupt line mapping tables say which INTFLAG flags
raise which line, and the ATDF's line names follow them:

- a line named after an INTFLAG field takes that field (ADC_RESRDY,
  TCC0_MC1, PDEC_MC0, OSC32KCTRL_XOSC32KRDY);
- <FIELD>_<n> or <FIELD><n> takes field <FIELD><n>, or bit n of a field
  <FIELD> (EIC_EXTINT_3, DAC_EMPTY_1);
- <NAME> takes the fields <NAME>0, <NAME>1.. (PIC32CM Lx DAC_UNDERRUN);
- a numbered line takes that INTFLAG bit (SERCOMn_0..2: DRE, TXC, RXC);
  "56" (PIC32CK SERCOMn_56) takes bits 5 and 6;
- OTHER takes every bit no other line takes; without an OTHER, the
  numbered line with the highest bit does (PIC32CZ SERCOMn_6: ERROR, bit 7).

Where the names do not settle it the IP's overlay does (irq_lines: a list
of layouts, each mapping some line names to field lists or "rest"); a
layout applies when the instance has every line it names. A layout that
names every line of the instance is the whole map: a field it leaves out
drives no line (EVSYS channels that are asynchronous only). An instance
still unsettled keeps the old rule (bit k drives line k, the bits above the
last line drive the last line) and the generator says so.

The overlay's irq_flags names the register whose fields all this is about
when it is not INTFLAG: an EVSYS line is raised by channels, and INTSTATUS
has a bit per channel (CHINTn: the channel's CHINTFLAG & CHINTENSET).
"""

from __future__ import annotations

import re

from .semantics import Diag, IpSem

ALL = 0xFFFFFFFF


def _intflag_fields(ip: IpSem) -> dict[str, int]:
    """INTFLAG field masks by name, over every view of the IP."""
    out: dict[str, int] = {}
    ov = ip.overlay if ip.overlay_status == "applied" else None
    for view in ip.views:
        flag = view.irq.flag if view.irq else "INTFLAG"
        if ov is not None and ov.irq_flags:
            flag = ov.irq_flags
        for r in view.regs:
            if r.name != flag:
                continue
            for f in r.fields:
                out[f.name] = out.get(f.name, 0) | f.mask
    return out


def _suffix(line: str, inst: str, module: str) -> str:
    for p in (inst, module):
        if line.startswith(p + "_"):
            return line[len(p) + 1:]
    return line


def default_masks(n: int) -> list[int]:
    """The old rule: bit k drives line k, the bits above the last line it."""
    return [1 << k for k in range(n - 1)] + [ALL & ~((1 << (n - 1)) - 1)]


def _by_name(s: str, fields: dict[str, int]) -> int | None:
    if s in fields:
        return fields[s]
    if s.replace("_", "") in fields:
        return fields[s.replace("_", "")]
    m = re.fullmatch(r"([A-Z][A-Z0-9]*?)_?(\d+)", s)
    if m and m.group(1) in fields:
        mask, n = fields[m.group(1)], int(m.group(2))
        bits = [b for b in range(32) if mask >> b & 1]
        if n < len(bits):
            return 1 << bits[n]
    numbered = [v for k, v in fields.items()
                if k.startswith(s) and k[len(s):].isdigit()]
    if numbered and not s.isdigit():
        out = 0
        for v in numbered:
            out |= v
        return out
    return None


def _numbered(s: str) -> int | None:
    if not s.isdigit():
        return None
    n = int(s)
    if n < 32:
        return 1 << n
    out = 0
    for d in s:
        out |= 1 << int(d)
    return out


def _layout(ip: IpSem, sfx: list[str]) -> dict | None:
    ov = ip.overlay
    if ov is None or ip.overlay_status != "applied":
        return None
    for layout in ov.irq_lines:
        if all(k in sfx for k in layout):
            return layout
    return None


def line_masks(ip: IpSem | None, inst: str, module: str,
               names: list[str]) -> tuple[list[int], str, list[Diag]]:
    """(mask per line, how it was found, diagnostics) for one instance
    whose NVIC lines are @names, in line order."""
    n = len(names)
    diags: list[Diag] = []
    fields = _intflag_fields(ip) if ip else {}
    if (ip and not fields and ip.overlay_status == "applied" and
            ip.overlay.irq_flags):
        diags.append(Diag("warning", inst, f"irq_flags {ip.overlay.irq_flags}"
                          ": no such register with fields"))
    sfx = [_suffix(nm, inst, module) for nm in names]
    layout = _layout(ip, sfx) if ip else None
    masks: list[int | None] = [None] * n
    rest = -1
    how = "names"
    for k, s in enumerate(sfx):
        if layout is not None and s in layout:
            how = "overlay"
            want = layout[s]
            if want == "rest":
                rest = k
                continue
            m = 0
            for f in want:
                m |= fields.get(f, 0)
            masks[k] = m
            continue
        if s == "OTHER":
            rest = k
            continue
        masks[k] = _by_name(s, fields)
    # Numbered lines take what the named ones leave them
    named = 0
    for k, s in enumerate(sfx):
        if masks[k] is not None:
            named |= masks[k]
    num_lines = []
    for k, s in enumerate(sfx):
        if masks[k] is None and k != rest:
            m = _numbered(s)
            if m is not None:
                masks[k] = m & ~named
                num_lines.append((m.bit_length(), k))
    unsettled = [names[k] for k in range(n) if masks[k] is None and k != rest]
    if unsettled:
        diags.append(Diag("info", inst, "IRQ lines " + ", ".join(unsettled) +
                          " name no INTFLAG field: bit k drives line k"))
        return default_masks(n), "default", diags
    taken = 0
    for m in masks:
        taken |= m or 0
    if rest < 0 and num_lines:
        rest = max(num_lines)[1]
    whole = layout is not None and all(s in layout for s in sfx)
    if rest >= 0:
        masks[rest] = (masks[rest] or 0) | (ALL & ~taken)
    elif not whole:
        left = [f for f, m in fields.items() if m & ~taken]
        if left:
            diags.append(Diag("info", inst, "IRQ lines take no line for "
                              "INTFLAG " + ", ".join(sorted(left)) +
                              ": bit k drives line k"))
            return default_masks(n), "default", diags
    return [m or 0 for m in masks], how, diags
