# Copyright (c) 2026 Clifford Swartz. MIT.
"""One isolated saved-recipe simulation. JSON stdin/stdout, no project scripts."""
import base64
import ctypes
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import sys
import threading
import time

MAX_REQUEST_BYTES = 1024 * 1024  # UTF-8 JSON frame including its newline


def read_request(stream):
    raw = stream.readline(MAX_REQUEST_BYTES + 1)
    if not raw:
        raise ValueError('Simulator request is empty')
    if len(raw) > MAX_REQUEST_BYTES or not raw.endswith(b'\n'):
        raise ValueError('Simulator request exceeds 1 MiB or is missing its newline')
    return json.loads(raw.decode('utf8'))


def own_processes():
    """The helper and all descendants die together, including on parent death."""
    if sys.platform != "win32":
        # Also isolate direct invocations before EOF can kill our process group.
        if os.getpgrp() != os.getpid():
            os.setsid()
        return None
    from ctypes import wintypes as w

    class Basic(ctypes.Structure):
        _fields_ = [("time1", ctypes.c_int64), ("time2", ctypes.c_int64),
                    ("flags", w.DWORD), ("min", ctypes.c_size_t),
                    ("max", ctypes.c_size_t), ("active", w.DWORD),
                    ("affinity", ctypes.c_size_t), ("priority", w.DWORD),
                    ("scheduling", w.DWORD)]

    class Io(ctypes.Structure):
        _fields_ = [(name, ctypes.c_uint64) for name in
                    ("read", "write", "other", "read_bytes", "write_bytes", "other_bytes")]

    class Limits(ctypes.Structure):
        _fields_ = [("basic", Basic), ("io", Io), ("process_memory", ctypes.c_size_t),
                    ("job_memory", ctypes.c_size_t), ("peak_process", ctypes.c_size_t),
                    ("peak_job", ctypes.c_size_t)]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, w.LPCWSTR]
    kernel.CreateJobObjectW.restype = w.HANDLE
    kernel.SetInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]
    kernel.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
    kernel.GetCurrentProcess.restype = w.HANDLE
    job = kernel.CreateJobObjectW(None, None)
    limits = Limits()
    limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not job or not kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)) or not kernel.AssignProcessToJobObject(job, kernel.GetCurrentProcess()):
        raise ctypes.WinError(ctypes.get_last_error())
    # Keep the sole, non-inherited job handle open until process exit. Windows
    # closes it even if VS Code kills this helper, terminating its descendants.
    return job


def parent_watch():
    sys.stdin.read()
    if sys.platform != "win32":
        os.killpg(os.getpgrp(), signal.SIGKILL)
    os._exit(2)


def sha(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def plan(config):
    from tools import store
    from tools.model_registry import coverage
    from tools.pp.qemu import find_qemu, machine_target
    folder = store.board(config["board"])
    if folder is None:
        raise ValueError("Unknown simulation board: " + config["board"])
    board_file = folder / "board.json"
    board = json.loads(board_file.read_text(encoding="utf8"))
    if board["device"].lower() != config["device"].lower():
        raise ValueError("Simulation board device does not match the physical target")
    revision = config.get("revision")
    if "execution" in config:
        if config["engine"] != "renode":
            raise ValueError("Explicit CPU execution settings require Renode")
        from tools.pp_renode.execution import profile
        config = {**config, "execution": profile(config["execution"])}
    if config["engine"] == "renode":
        from tools.pp_renode.platform import default_revision
        device = json.loads(store.path("devices/" + board["device"] + ".json").read_text(encoding="utf8"))
        revisions = device["core"].get("revisions") or {}
        if revision is None:
            revision = default_revision(device)
        if revision is not None and (type(revision) is not int or not 0 <= revision <= 15 or
                (revisions and revision not in revisions.values())):
            raise ValueError("Choose a declared silicon revision for the exact simulation device")
        config = {**config, "revision": revision}
    elif revision is not None:
        raise ValueError("An explicit simulation revision requires Renode")
    if 'nvm_timing_profile' in config:
        if config['engine'] != 'renode':
            raise ValueError('NVM timing profiles require Renode')
        from tools.pp_renode.nvm_timing import profile as nvm_profile
        config = {**config, 'nvm_timing': nvm_profile(config['nvm_timing_profile'], board['device'], revision)}
    catalog = coverage(device=board["device"])
    model = catalog["models"][0]
    features = {f["id"]: f for f in model["features"]}
    required, gaps = [], []
    if config.get('nvm_timing', {}).get('is_stress_scenario'):
        gaps.append(dict(kind='simulation_scenario', profile=config['nvm_timing']['id'],
            detail='Published-limit NVM timing stress scenario; not physical timing equivalence or electrical qualification.'))
    for name in config.get("required_features", []):
        feature = features.get(name)
        row = {"id": name, "status": feature["status"] if feature else "unreviewed",
               "limitations": feature["limitations"] if feature else ["No reviewed per-feature catalog entry."]}
        required.append(row)
        if row["status"] in ("unsupported", "unreviewed"):
            gaps.append({"kind": "catalog", **row})
    runtime = None
    try:
        if config["engine"] == "qemu":
            if (board.get("kit") or {}).get("engine") == "renode":
                raise ValueError("This board requires Renode; it has no QEMU model")
            binary = find_qemu(target=machine_target(board["machine"]))
        else:
            from tools.pp_renode.run import find_renode
            binary = find_renode()
        runtime = {"binary": str(binary.resolve()), "sha256": sha(binary)}
        if "execution" in config:
            runtime["execution"] = config["execution"]
        if config["engine"] == "renode":
            from tools.pp_renode.native_contract import artifact
            native = artifact(binary, board['device'], config.get('revision'))
            if native:
                runtime['native_core'] = native
            from tools.pp_renode.assembly import sources
            from tools.pp_renode import run as renode_run_module
            from tools.pp import runner as pp_runner_module
            files = sorted(sources(), key=lambda p: p.name)
            files += sorted(Path(renode_run_module.__file__).parent.glob("*.py"))
            files += [Path(pp_runner_module.__file__), Path(__file__)]
            runtime["model_and_runner_sha256"] = hashlib.sha256(json.dumps([(p.name, sha(p)) for p in files]).encode()).hexdigest()
            runtime["model_and_runner_files"] = len(files)
    except (RuntimeError, ValueError, ImportError, OSError) as exc:
        runtime = None
        gaps.append({"kind": "runtime_unavailable", "detail": str(exc)})
    return {**config, "device": board["device"], "machine": board["machine"],
            "board_sha256": sha(board_file), "runtime": runtime,
            "coverage": {"model_version": model["model_version"], "required_features": required,
                         "limitations": features.get("firmware", {}).get("limitations", []),
                         "note": catalog["validation_note"], "gaps": gaps,
                         "runtime_diagnostics": "unimplemented/guest-error log" if config["engine"] == "qemu" else "Renode logger with verified Debug-level begin/end markers"}}


def transcript(raw, config, reason, duration):
    text = raw.decode("utf8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")[:-1]
    start = config.get("start_line")
    index = lines.index(start) if start and start in lines else 0
    synchronized = not start or start in lines
    if reason != "output_limit":
        if any(re.fullmatch(r"PP:EXIT \d+", s) and int(s[8:]) != 0 for s in lines):
            reason = "firmware_exit"
        elif synchronized and config["completion_line"] in lines[index:]:
            reason = "complete"
        elif synchronized and any(re.fullmatch(r"PP:EXIT \d+", s) for s in lines[index:]):
            reason = "firmware_exit"
    prefix = "\n".join(text.split("\n")[:index]) + ("\n" if index else "")
    return {"text": text[len(prefix):] if synchronized else "", "startup_text": prefix if synchronized else text,
            "synchronized": synchronized, "reason": reason, "bytes": len(raw), "duration_ms": duration,
            "raw_base64": base64.b64encode(raw).decode("ascii"), "raw_sha256": hashlib.sha256(raw).hexdigest()}


class OutputLimit(Exception):
    pass


def capture_limit(config):
    value = config.get('max_bytes', 65536)
    if type(value) is not int or not 1024 <= value <= 262144:
        raise ValueError('Serial max_bytes must be an integer from 1024 to 262144')
    return value


def execute(config):
    from tools.pp import RunOptions, run
    expected = config["simulation"]
    plan_config = {k: expected[k] for k in ("board", "engine", "device", "timeout_ms", "required_features", "revision", "execution", "nvm_timing_profile") if k in expected}
    current = plan(plan_config)
    if current != expected:
        raise ValueError("Simulator runtime or board coverage changed; run firmware_plan again")
    limit = capture_limit(config['serial'])
    stimulus = config.get('uart_stimulus')
    uart_options = {}
    if 'uart_stimulus' in config:
        if (not isinstance(stimulus, dict) or set(stimulus) != {'base64', 'delay_ms'} or
                not isinstance(stimulus['base64'], str) or len(stimulus['base64']) > 1368 or
                type(stimulus['delay_ms']) is not int or not 1 <= stimulus['delay_ms'] <= 1000):
            raise ValueError('Supply a bounded UART stimulus and delay')
        try:
            payload = base64.b64decode(stimulus['base64'], validate=True)
        except (ValueError, TypeError) as exc:
            raise ValueError('UART stimulus must use canonical base64') from exc
        if not 1 <= len(payload) <= 1024 or base64.b64encode(payload).decode() != stimulus['base64']:
            raise ValueError('UART stimulus must contain 1..1024 canonical bytes')
        if current['engine'] != 'renode':
            raise ValueError('Saved UART stimulus requires Renode')
        uart_options = dict(uart_input=payload, uart_input_delay_s=stimulus['delay_ms'] / 1000)
    if not current["runtime"]:
        return {"status": "coverage_gap", "coverage": current["coverage"], "runtime": None}
    elf = Path(config["elf"])
    if sha(elf) != config["firmware_sha256"]:
        raise ValueError("ELF snapshot changed before simulation")
    raw = bytearray()
    def uart(chunk):
        raw.extend(chunk[:limit + 1 - len(raw)])
        if len(raw) > limit:
            raise OutputLimit()
    started = time.monotonic()
    try:
        result = run(RunOptions(elf=elf, machine=current["machine"], engine=current["engine"],
                               qemu=current["runtime"]["binary"] if current["engine"] == "qemu" else None,
                               timeout_s=current["timeout_ms"] / 1000, on_uart=uart, revision=current.get("revision"),
                               **({'nvm_timing_profile':current['nvm_timing_profile']} if 'nvm_timing_profile' in current else {}),
                               **current.get("execution", {}), **uart_options))
        evidence = result.to_dict()
        evidence.pop("uart", None)
        if current.get("execution"):
            receipt = evidence.get("execution") or {}
            if receipt.get("verified") is not True or receipt.get("before") != current["execution"] or receipt.get("after") != current["execution"]:
                raise ValueError("Simulator did not attest the approved execution settings before and after the run")
        if current.get('nvm_timing'):
            receipt = evidence.get('nvm_timing') or {}
            if (receipt.get('configuration_verified') is not True or receipt.get('profile') != current['nvm_timing'] or
                not re.fullmatch(r'[0-9a-f]{64}', str(receipt.get('platform_sha256', '')))):
                raise ValueError('Simulator did not verify the approved NVM timing platform configuration')
        reason = result.status
    except OutputLimit:
        detail = 'Simulator UART exceeded 64 KiB' if limit == 65536 else f'Simulator UART exceeded {limit} bytes'
        evidence, reason = {"detail": detail}, "output_limit"
    if sha(elf) != config["firmware_sha256"] or sha(current["runtime"]["binary"]) != current["runtime"]["sha256"]:
        raise ValueError("Simulator runtime or ELF changed during simulation")
    if current["engine"] == "renode" and plan(plan_config) != expected:
        raise ValueError("Renode models or runner changed during simulation")
    serial = transcript(bytes(raw[:limit]), config["serial"], reason, round((time.monotonic() - started) * 1000))
    serial["transport"] = "UART socket bytes" if current["engine"] == "qemu" else "UTF-8 re-encoded Renode console text"
    gaps = current["coverage"]["gaps"][:]
    summary = evidence.get("unimplemented_summary", {})
    if summary.get("counts", {}).get("unimp", 0):
        gaps.append({"kind": "observed_unimplemented", "count": summary["counts"]["unimp"],
                     "detail": "The exercised path accessed unimplemented model behavior."})
    if summary.get("counts", {}).get("guest_error", 0):
        gaps.append({"kind": "guest_errors", "count": summary["counts"]["guest_error"],
                     "detail": "Invalid/guest-error accesses observed; cause is not established."})
    if current["engine"] == "renode":
        diagnostics = evidence.get("diagnostics") or {}
        if not diagnostics.get("available"):
            gaps.append({"kind": "diagnostics_unavailable", "detail": "Renode diagnostic begin/end markers were not both observed."})
        if summary.get("counts", {}).get("other", 0):
            gaps.append({"kind": "other_diagnostics", "count": summary["counts"]["other"], "detail": "Additional Renode warnings/errors observed; cause is not established."})
    # Retain aggregate counts; bound model diagnostics before IPC/reporting.
    if "groups" in summary:
        summary["groups_truncated"] = len(summary["groups"]) > 64
        summary["groups"] = summary["groups"][:64]
        for group in summary["groups"]:
            for key, value in list(group.items()):
                if isinstance(value, str):
                    group[key] = value[:1024]
                elif isinstance(value, list):
                    group[key] = [item[:1024] if isinstance(item, str) else item for item in value[:8]]
    if "instances" in summary:
        summary["instances_truncated"] = len(summary["instances"]) > 64
        summary["instances"] = dict(list(summary["instances"].items())[:64])
    if isinstance(evidence.get("diagnostics"), dict):
        evidence["diagnostics"]["summary"] = summary
    for key in ("qemu_stderr_tail", "detail"):
        if isinstance(evidence.get(key), str):
            evidence[key] = evidence[key][-8192:]
    return {"serial": serial, "runner": evidence, "runtime": current["runtime"],
            "firmware_sha256": config["firmware_sha256"], "coverage": {**current["coverage"], "gaps": gaps}}


if __name__ == "__main__":
    try:
        # Engine root is extension-owned configuration, never a project script.
        sys.path.insert(0, sys.argv[1])
        job = own_processes()
        # Node writes UTF-8 JSON. Redirected Windows stdin otherwise uses
        # the locale code page and can corrupt Unicode coverage/path data,
        # falsely appearing to change the approved simulation plan.
        request = read_request(sys.stdin.buffer)
        threading.Thread(target=parent_watch, daemon=True).start()
        result = plan(request["config"]) if request["action"] == "plan" else execute(request)
        print(json.dumps({"result": result}), flush=True)
    except Exception as exc:
        print(json.dumps({"error": str(exc)}), flush=True)
        sys.exit(1)
