# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Parallel verification sweep across ALL supported-ISA Microchip EDC (.PIC)
devices installed under ~/.mchp_packs/Microchip/ in MIT Renode 1.17.

Covers:
  - 16Exxx  (Enhanced mid-range PIC16  -> pic16gen  + pic16.py  + translate-pic16-le.so)
  - 18xxxx  (PIC18 / PIC18v6           -> pic18gen  + pic18.py  + translate-pic18-le.so)
  - 24xxxx  (PIC24F / PIC24E / PIC24H  -> pic24gen  + pic24.py  + translate-pic24-le.so)
  - 30xxxx  (dsPIC30F                  -> pic24gen  + pic24.py  + translate-pic24-le.so)
  - 33xxxx  (dsPIC33C / dsPIC33E / F   -> pic24gen  + pic24.py  + translate-pic24-le.so)

Excludes:
  - 32xxxx, arm32bit, avr8 (already covered by ATDFs / verify_all_atdf_chips.py)
  - 33Axxx (dsPIC33AK — unsupported 32-bit dsPIC33A ISA)
  - baseline/mid-range 10/12/16xxxx (not enhanced mid-range 16Exxx)

Runs two multiprocessing stages:
  Stage 1 (N emit workers): compile/cache EDC descriptor + emit Renode .repl.
  Stage 2 (M Renode 1.17 workers): live `LoadPlatformDescription` + setup commands.
"""

from __future__ import annotations

import argparse
import collections
import concurrent.futures
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _pack_name(p: Path) -> str:
    return p.parts[-4] if len(p.parts) >= 4 else ""


def _stage1_emit(args: tuple[str, str, str, str, str, str, bool]) -> dict[str, Any]:
    dev_id, pic_str, arch, iset, family, out_root, no_cache = args
    pic_path = Path(pic_str)
    pack = _pack_name(pic_path)
    is_debug_header = "_as_" in dev_id

    from tools.pp_renode import platform
    from tools.pp_renode.edc_cache import load_or_compile_edc_device

    out_dir = Path(out_root) / dev_id
    try:
        dev = load_or_compile_edc_device(dev_id, use_cache=not no_cache, pic_path=pic_path)
        compile_mode = dev.get("_compile_mode", "checked_in")
    except Exception as exc:
        return {
            "device": dev_id,
            "arch": arch,
            "instruction_set": iset,
            "family": family,
            "pack": pack,
            "is_debug_header": is_debug_header,
            "status": "compile_failed",
            "stage": "compile",
            "error": f"{type(exc).__name__}: {exc}"[:300],
            "compile_mode": "error",
        }

    try:
        plat = platform.generate_device(dev_id, out_dir, dev=dev)
        return {
            "device": dev_id,
            "arch": arch,
            "instruction_set": iset,
            "family": family,
            "pack": pack,
            "is_debug_header": is_debug_header,
            "status": "emitted",
            "stage": "emit",
            "error": "",
            "compile_mode": compile_mode,
            "repl": str(plat.repl),
            "models": [str(m.resolve()) for m in plat.models],
            "setup": list(plat.setup),
        }
    except Exception as exc:
        return {
            "device": dev_id,
            "arch": arch,
            "instruction_set": iset,
            "family": family,
            "pack": pack,
            "is_debug_header": is_debug_header,
            "status": "emit_failed",
            "stage": "emit",
            "error": f"{type(exc).__name__}: {exc}"[:300],
            "compile_mode": compile_mode,
        }


def _stage2_renode_chunk(args: tuple[list[dict[str, Any]], int]) -> list[dict[str, Any]]:
    items, recycle_every = args
    from tools.pp_renode.host import Host
    from tools.pp_renode.run import _monitor_path

    def _new_host() -> Host:
        host = Host()
        host.start()
        return host

    h = _new_host()
    loaded: set[str] = set()
    ran_in_host = 0
    results: list[dict[str, Any]] = []
    try:
        for item in items:
            if item["status"] != "emitted":
                results.append(item)
                continue
            if recycle_every > 0 and ran_in_host >= recycle_every:
                try:
                    h.close()
                except Exception:
                    pass
                h = _new_host()
                loaded.clear()
                ran_in_host = 0

            dev_id = item["device"]
            for attempt in range(2):
                try:
                    for m in item["models"]:
                        if m not in loaded:
                            h.execute(f"include @{_monitor_path(Path(m))}")
                            loaded.add(m)
                    o1 = h.execute(f'mach create "{dev_id}"')
                    o2 = h.execute(f"machine LoadPlatformDescription @{_monitor_path(Path(item['repl']))}")
                    o3 = "\n".join(h.execute(cmd) for cmd in item["setup"])
                    h.execute("mach clear")
                    ran_in_host += 1
                    bad = [
                        ln.strip()
                        for ln in (o1 + "\n" + o2 + "\n" + o3).splitlines()
                        if "error" in ln.lower() or "exception" in ln.lower()
                    ]
                    rec = dict(item)
                    rec.pop("repl", None)
                    rec.pop("models", None)
                    rec.pop("setup", None)
                    if bad:
                        rec["status"] = "renode_failed"
                        rec["stage"] = "renode"
                        rec["error"] = " | ".join(bad[:2])[:350]
                    else:
                        rec["status"] = "pass"
                        rec["stage"] = "renode"
                        rec["error"] = ""
                    results.append(rec)
                    break
                except Exception as exc:
                    was_dirty = ran_in_host > 0
                    try:
                        h.close()
                    except Exception:
                        pass
                    h = _new_host()
                    loaded.clear()
                    ran_in_host = 0
                    # If the host died after running earlier machines (tlib/native resource pressure),
                    # retry once on a clean Host before attributing the crash to this chip.
                    if attempt == 0 and was_dirty:
                        continue
                    rec = dict(item)
                    rec.pop("repl", None)
                    rec.pop("models", None)
                    rec.pop("setup", None)
                    rec["status"] = "renode_crash"
                    rec["stage"] = "renode"
                    rec["error"] = f"{type(exc).__name__}: {exc}"[:300]
                    results.append(rec)
                    break
    finally:
        try:
            h.close()
        except Exception:
            pass
    return results


def _normalize_err(err: str) -> str:
    s = re.sub(r"0x[0-9A-Fa-f]+", "0xHEX", err)
    s = re.sub(r"@[A-Za-z]:\\[^\s'\"]+", "@<REPL>", s)
    s = re.sub(r"line \d+", "line N", s)
    s = re.sub(r":\d+:\d+:", ":L:C:", s)
    s = re.sub(r"'(pic|dspic|ac)[a-z0-9_]+'", "'<DEV>'", s, flags=re.I)
    return s[:180]


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Sweep all installed EDC (.PIC) PIC16/PIC18/PIC24/dsPIC30/dsPIC33 chips in Renode 1.17."
    )
    ap.add_argument("--arch", help="Filter edc:arch by regex (e.g. '16Exxx|18xxxx')")
    ap.add_argument("--family", help="Filter family by regex (e.g. 'pic16|pic18|pic24')")
    ap.add_argument("--exclude-headers", action="store_true",
                    help="Exclude MPLAB ICD debug header variants (*_as_*)")
    ap.add_argument("--no-cache", action="store_true",
                    help="Bypass ~/.pp/cache/devices/ and recompile every .PIC fresh")
    ap.add_argument("--limit", type=int, default=0, help="Limit number of chips for quick test")
    ap.add_argument("--emit-workers", type=int, default=min(8, os.cpu_count() or 4))
    ap.add_argument("--renode-workers", type=int, default=4)
    ap.add_argument("--recycle-every", type=int, default=30,
                    help="Restart each Renode Host() after N machines to avoid native tlib exhaustion (0=never)")
    ap.add_argument("--out-json", type=Path, help="Write full structured sweep results JSON here")
    args = ap.parse_args()

    from tools.pp_renode.edc_cache import (
        ATDF_COVERED_ARCHS,
        SUPPORTED_EDC_ARCHS,
        edc_catalog,
    )

    t0 = time.time()
    catalog = edc_catalog()
    total_unique_pic = len(catalog)

    skipped_counts: collections.Counter[tuple[str, str]] = collections.Counter()
    supported_entries: list[tuple[str, Path, str, str, str]] = []

    for dev_id, (pic_path, arch, iset, fam) in sorted(catalog.items()):
        if arch in SUPPORTED_EDC_ARCHS:
            supported_entries.append((dev_id, pic_path, arch, iset, fam))
        elif arch in ATDF_COVERED_ARCHS:
            skipped_counts[(arch, "atdf_covered")] += 1
        else:
            skipped_counts[(arch, "unsupported_isa")] += 1

    entries = supported_entries
    if args.arch:
        rx = re.compile(args.arch, re.I)
        entries = [e for e in entries if rx.search(e[2])]
    if args.family:
        rx = re.compile(args.family, re.I)
        entries = [e for e in entries if rx.search(e[4])]
    if args.exclude_headers:
        entries = [e for e in entries if "_as_" not in e[0]]
    if args.limit > 0:
        entries = entries[:args.limit]

    print(
        f"[edc-sweep] Indexed {total_unique_pic} unique .PIC files in {time.time()-t0:.1f}s "
        f"({len(supported_entries)} supported-ISA EDC-only; {len(entries)} selected)",
        flush=True,
    )
    if skipped_counts:
        skip_str = ", ".join(f"{a}={c} ({why})" for (a, why), c in sorted(skipped_counts.items()))
        print(f"[edc-sweep] Excluded non-EDC-target .PICs: {skip_str}", flush=True)

    print(
        f"[edc-sweep] Stage 1: compiling & emitting .repl for {len(entries)} chips ({args.emit_workers} workers)...",
        flush=True,
    )
    with tempfile.TemporaryDirectory(prefix="pp_edc_sweep_") as td:
        work = [
            (dev_id, str(pic_path), arch, iset, fam, td, args.no_cache)
            for dev_id, pic_path, arch, iset, fam in entries
        ]
        emitted: list[dict[str, Any]] = []
        with concurrent.futures.ProcessPoolExecutor(max_workers=args.emit_workers) as ex:
            for i, res in enumerate(ex.map(_stage1_emit, work, chunksize=8), start=1):
                emitted.append(res)
                if i % 100 == 0 or i == len(work):
                    ok = sum(1 for r in emitted if r["status"] == "emitted")
                    cf = sum(1 for r in emitted if r["status"] == "compile_failed")
                    ef = sum(1 for r in emitted if r["status"] == "emit_failed")
                    print(
                        f"  [stage1] {i}/{len(work)} ({ok} emitted, {cf} compile_failed, "
                        f"{ef} emit_failed, {time.time()-t0:.1f}s)",
                        flush=True,
                    )

        to_test = [r for r in emitted if r["status"] == "emitted"]
        failed_stage1 = [r for r in emitted if r["status"] != "emitted"]
        n_rw = max(1, min(args.renode_workers, len(to_test)))
        print(
            f"[edc-sweep] Stage 2: live Renode 1.17 load of {len(to_test)} emitted chips across {n_rw} workers...",
            flush=True,
        )
        # Round-robin by family/arch so each worker loads each PIC C# model set cleanly
        chunks = [(to_test[i::n_rw], args.recycle_every) for i in range(n_rw)]
        verified: list[dict[str, Any]] = []
        if to_test:
            with concurrent.futures.ProcessPoolExecutor(max_workers=n_rw) as ex:
                for chunk_res in ex.map(_stage2_renode_chunk, chunks):
                    verified.extend(chunk_res)
        all_res = sorted(failed_stage1 + verified, key=lambda r: r["device"])

    dt = time.time() - t0
    by_status = collections.Counter(r["status"] for r in all_res)
    by_arch: dict[str, collections.Counter[str]] = collections.defaultdict(collections.Counter)
    by_family: dict[str, collections.Counter[str]] = collections.defaultdict(collections.Counter)
    by_iset: dict[tuple[str, str], collections.Counter[str]] = collections.defaultdict(collections.Counter)
    for r in all_res:
        by_arch[r["arch"]][r["status"]] += 1
        by_family[r["family"]][r["status"]] += 1
        by_iset[(r["arch"], r["instruction_set"])][r["status"]] += 1

    total_tested = len(all_res)
    passed_total = by_status["pass"]
    silicon_only = [r for r in all_res if not r.get("is_debug_header")]
    silicon_pass = sum(1 for r in silicon_only if r["status"] == "pass")

    print(f"\n=== EDC SWEEP COMPLETE in {dt:.1f}s ===", flush=True)
    print(
        f"Supported EDC chips tested: {total_tested} | LIVE PASS: {passed_total}/{total_tested} "
        f"({100.0 * passed_total / max(1, total_tested):.1f}%)",
        flush=True,
    )
    print(
        f"Excluding debug headers (*_as_*): {silicon_pass}/{len(silicon_only)} "
        f"({100.0 * silicon_pass / max(1, len(silicon_only)):.1f}%)",
        flush=True,
    )
    print(f"Status counts: {dict(by_status)}", flush=True)

    print("\nBy edc:arch:", flush=True)
    for arch, c in sorted(by_arch.items(), key=lambda kv: -sum(kv[1].values())):
        tot = sum(c.values())
        print(f"  {arch:10s}: {c['pass']:4d}/{tot:4d} PASS ({100.0*c['pass']/max(1,tot):5.1f}%) | {dict(c)}", flush=True)

    print("\nBy family:", flush=True)
    for fam, c in sorted(by_family.items(), key=lambda kv: -sum(kv[1].values())):
        tot = sum(c.values())
        print(f"  {fam:10s}: {c['pass']:4d}/{tot:4d} PASS ({100.0*c['pass']/max(1,tot):5.1f}%) | {dict(c)}", flush=True)

    print("\nBy (edc:arch, instruction_set):", flush=True)
    for (arch, iset), c in sorted(by_iset.items(), key=lambda kv: -sum(kv[1].values())):
        tot = sum(c.values())
        print(f"  {arch:8s} | {iset:18s}: {c['pass']:4d}/{tot:4d} PASS | {dict(c)}", flush=True)

    buckets: dict[tuple[str, str, str], list[str]] = collections.defaultdict(list)
    for r in all_res:
        if r["status"] != "pass":
            buckets[(r["arch"], r["status"], _normalize_err(r["error"]))].append(r["device"])

    bucket_list = []
    if buckets:
        print("\nFailure Buckets:", flush=True)
        for (arch, st, msg), devs in sorted(buckets.items(), key=lambda kv: -len(kv[1])):
            sample = ", ".join(devs[:6])
            print(f"  [{len(devs):3d}] ({arch} / {st}) {msg}  e.g. [{sample}]", flush=True)
            bucket_list.append({
                "arch": arch,
                "status": st,
                "count": len(devs),
                "normalized_error": msg,
                "samples": devs[:10],
            })

    if args.out_json:
        payload = {
            "summary": {
                "total_unique_pic_files": total_unique_pic,
                "excluded_non_target_pic_files": {
                    f"{a}:{why}": c for (a, why), c in sorted(skipped_counts.items())
                },
                "supported_edc_tested": total_tested,
                "renode_117_verified_pass": passed_total,
                "supported_edc_silicon_only_tested": len(silicon_only),
                "supported_edc_silicon_only_pass": silicon_pass,
                "status_counts": dict(by_status),
                "elapsed_seconds": round(dt, 2),
                "by_arch": {
                    a: {
                        "total": sum(c.values()),
                        "pass": c["pass"],
                        "failed": sum(c.values()) - c["pass"],
                        "statuses": dict(c),
                    }
                    for a, c in sorted(by_arch.items())
                },
                "by_family": {
                    f: {
                        "total": sum(c.values()),
                        "pass": c["pass"],
                        "failed": sum(c.values()) - c["pass"],
                        "statuses": dict(c),
                    }
                    for f, c in sorted(by_family.items())
                },
                "by_instruction_set": {
                    f"{a}:{iset}": {
                        "total": sum(c.values()),
                        "pass": c["pass"],
                        "failed": sum(c.values()) - c["pass"],
                        "statuses": dict(c),
                    }
                    for (a, iset), c in sorted(by_iset.items())
                },
            },
            "failure_buckets": bucket_list,
            "chips": all_res,
        }
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        print(f"\nWrote detailed results to {args.out_json}", flush=True)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
