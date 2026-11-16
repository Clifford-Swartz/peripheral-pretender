# Copyright (c) 2026 Clifford Swartz. MIT.
"""Observed Renode model diagnostics, with proof that Debug logging was active."""
from dataclasses import replace
import re
from tools.pp.unimp import LogSummary, parse_line, UNIMP, GUEST_ERROR, OTHER

_LEVEL = re.compile(r"\[(NOISY|DEBUG|INFO|WARNING|ERROR|FATAL)\]\s*(.*)", re.I)
_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_UNIMP = re.compile(r"unimplemented|not implemented|not modell?ed|no (?:behavior|behaviour|peripheral) model|unsupported|PP_UNIMPLEMENTED", re.I)
_INVALID = re.compile(r"unhandled (?:read|write)|(?:read|write|access).*?(?:unmapped|non.?existing|not mapped|unregistered)|PP_GUEST_ERROR", re.I)


def markers(token):
    return "PP_DIAGNOSTICS_BEGIN_" + token, "PP_DIAGNOSTICS_END_" + token


def marker_command(marker, *, drain=False):
    # Debug entries are filtered by the backend when the asynchronous consumer
    # drains them. Seal this marker and all preceding evidence before callers
    # lower the level or replace the file backend.
    flush = '; Logger.Flush()' if drain else ''
    return ('python "from Antmicro.Renode.Logging import Logger, LogLevel; '
            f"Logger.Log(LogLevel.Debug, '{marker}'){flush}\"")


def summarize(log, token):
    summary = LogSummary()
    begin, end = markers(token)
    started = finished = False
    warning_count = error_count = 0
    tail = []
    for raw in log.splitlines():
        line = _ANSI.sub("", raw).replace("\0", "")
        match = _LEVEL.search(line)
        if not match:
            continue
        level, message = match[1].upper(), match[2]
        if begin in message:
            started = True
            continue
        if end in message:
            finished = started
            continue
        if not started or finished:
            continue
        if _UNIMP.search(message):
            kind = UNIMP
        elif _INVALID.search(message):
            kind = GUEST_ERROR
        elif level in ("WARNING", "ERROR", "FATAL"):
            kind = OTHER
        else:
            continue
        warning_count += level == "WARNING"
        error_count += level in ("ERROR", "FATAL")
        entry = parse_line(message)
        if entry:
            summary.add(replace(entry, kind=kind, line=line[:2048]))
        tail.append(line[:2048])
        tail = tail[-32:]
    return {"available": started and finished, "source": "Renode logger at Noisy/Debug and above",
            "begin_observed": started, "end_observed": finished,
            "warning_count": warning_count, "error_count": error_count,
            "summary": summary.as_dict(), "tail": tail,
            "scope": "Observed logged accesses only. Generic register accesses are deduplicated per register/direction; counts are emitted messages, not all bus transactions. Empty diagnostics do not establish model completeness."}
