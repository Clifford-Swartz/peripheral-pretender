# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Parallel verification sweep across ALL unique Microchip ATDF silicon parts
installed under ~/.mchp_packs/Microchip/ in MIT Renode 1.17.

Runs two fast multiprocessing stages:
  Stage 1 (16 workers): compile/cache descriptor + emit Renode .repl for every chip.
  Stage 2 (N Renode 1.17 workers): live `LoadPlatformDescription` + setup commands.

Outputs:
  - Detailed failure buckets to stdout
  - Optional verified chip matrix JSON + Markdown (`--write-matrix`)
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

UNSUPPORTED_ARCHS: set[str] = set()


def _peek_arch(atdf_path: Path) -> tuple[str, str]:
    txt = atdf_path.read_text(encoding="utf-8", errors="ignore")[:4000]
    m1 = re.search(r'architecture="([^"]+)"', txt)
    m2 = re.search(r'family="([^"]+)"', txt)
    return (m1.group(1) if m1 else "UNKNOWN"), (m2.group(1) if m2 else "")


def _stage1_emit(args: tuple[str, str, str]) -> dict[str, Any]:
    dev_id, atdf_str, out_root = args
    atdf_path = Path(atdf_str)
    arch, family = _peek_arch(atdf_path)
    if arch in UNSUPPORTED_ARCHS:
        return {
            "device": dev_id, "arch": arch, "family": family, "pack": atdf_path.parts[-4] if len(atdf_path.parts) >= 4 else "",
            "status": "unsupported_isa", "stage": "isa", "error": f"No tlib core for {arch}",
            "compile_mode": "skipped",
        }
    from tools.pp_renode import platform
    from tools.pp_renode.atdf_cache import load_or_compile_device

    out_dir = Path(out_root) / dev_id
    try:
        dev = load_or_compile_device(dev_id)
        compile_mode = dev.get("_compile_mode", "checked_in")
        plat = platform.generate_device(dev_id, out_dir, dev=dev)
        return {
            "device": dev_id, "arch": arch, "family": family,
            "pack": atdf_path.parts[-4] if len(atdf_path.parts) >= 4 else "",
            "status": "emitted", "stage": "emit", "error": "",
            "compile_mode": compile_mode,
            "fallback_reason": dev.get("_mchpgen_fallback_reason", ""),
            "repl": str(plat.repl),
            "models": [str(m.resolve()) for m in plat.models],
            "setup": list(plat.setup),
        }
    except Exception as exc:
        return {
            "device": dev_id, "arch": arch, "family": family,
            "pack": atdf_path.parts[-4] if len(atdf_path.parts) >= 4 else "",
            "status": "emit_failed", "stage": "emit",
            "error": f"{type(exc).__name__}: {exc}"[:300],
            "compile_mode": "error",
        }


def _stage2_renode_chunk(items: list[dict[str, Any]], recycle_every: int = 40) -> list[dict[str, Any]]:
    from tools.pp_renode.host import Host
    from tools.pp_renode.run import _monitor_path

    def _new_host():
        host = Host()
        host.start()
        return host, set()

    h, loaded = _new_host()
    since_recycle = 0
    results: list[dict[str, Any]] = []
    try:
        for item in items:
            if item["status"] != "emitted":
                results.append(item)
                continue
            dev_id = item["device"]
            if recycle_every > 0 and since_recycle >= recycle_every:
                try:
                    h.close()
                except Exception:
                    pass
                h, loaded = _new_host()
                since_recycle = 0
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
                    since_recycle += 1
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
                    try:
                        h.close()
                    except Exception:
                        pass
                    h, loaded = _new_host()
                    since_recycle = 0
                    if attempt == 1:
                        rec = dict(item)
                        rec.pop("repl", None)
                        rec.pop("models", None)
                        rec.pop("setup", None)
                        rec["status"] = "renode_crash"
                        rec["stage"] = "renode"
                        rec["error"] = f"{type(exc).__name__}: {exc}"[:300]
                        results.append(rec)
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
    return s[:160]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--arch", help="Filter to architectures matching regex (e.g. AVR|MIPS)")
    ap.add_argument("--limit", type=int, default=0, help="Limit number of chips for quick test")
    ap.add_argument("--emit-workers", type=int, default=min(12, os.cpu_count() or 4))
    ap.add_argument("--renode-workers", type=int, default=6)
    ap.add_argument("--out-json", type=Path, help="Write full results JSON here")
    ap.add_argument("--write-matrix", action="store_true",
                    help="Write catalog/chips-renode-verified.json and docs/research/chips-renode-verified.md")
    args = ap.parse_args()

    from tools.pp_renode.atdf_cache import atdf_index
    idx = atdf_index()
    entries = sorted(idx.items())
    if args.arch:
        rx = re.compile(args.arch, re.I)
        entries = [(k, p) for k, p in entries if rx.search(_peek_arch(p)[0])]
    if args.limit > 0:
        entries = entries[:args.limit]

    t0 = time.time()
    print(f"[sweep] Stage 1: compiling & emitting .repl for {len(entries)} unique ATDF chips ({args.emit_workers} workers)...", flush=True)
    with tempfile.TemporaryDirectory(prefix="pp_sweep_") as td:
        work = [(k, str(p), td) for k, p in entries]
        emitted: list[dict[str, Any]] = []
        with concurrent.futures.ProcessPoolExecutor(max_workers=args.emit_workers) as ex:
            for i, res in enumerate(ex.map(_stage1_emit, work, chunksize=8), start=1):
                emitted.append(res)
                if i % 200 == 0 or i == len(work):
                    ok = sum(1 for r in emitted if r["status"] == "emitted")
                    fail = sum(1 for r in emitted if r["status"] == "emit_failed")
                    print(f"  [stage1] {i}/{len(work)} ({ok} emitted, {fail} emit_failed, {time.time()-t0:.1f}s)", flush=True)

        to_test = [r for r in emitted if r["status"] == "emitted"]
        skipped_or_failed = [r for r in emitted if r["status"] != "emitted"]
        t1 = time.time()
        n_rw = max(1, min(args.renode_workers, len(to_test)))
        print(f"[sweep] Stage 2: live Renode 1.17 load of {len(to_test)} emitted chips across {n_rw} Renode workers...", flush=True)
        chunks = [to_test[i::n_rw] for i in range(n_rw)]
        verified: list[dict[str, Any]] = []
        if to_test:
            with concurrent.futures.ProcessPoolExecutor(max_workers=n_rw) as ex:
                for chunk_res in ex.map(_stage2_renode_chunk, chunks):
                    verified.extend(chunk_res)
        all_res = sorted(skipped_or_failed + verified, key=lambda r: r["device"])

    dt = time.time() - t0
    by_status = collections.Counter(r["status"] for r in all_res)
    by_arch: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    for r in all_res:
        by_arch[r["arch"]][r["status"]] += 1

    supported_total = sum(1 for r in all_res if r["status"] != "unsupported_isa")
    passed_total = by_status["pass"]
    print(f"\n=== SWEEP COMPLETE in {dt:.1f}s ===", flush=True)
    print(f"Total unique ATDF chips: {len(all_res)} | Supported ISA: {supported_total} | LIVE PASS: {passed_total}/{supported_total} ({100.0*passed_total/max(1,supported_total):.1f}%)", flush=True)
    print(f"Status counts: {dict(by_status)}", flush=True)
    print("\nBy Architecture:", flush=True)
    for arch, c in sorted(by_arch.items(), key=lambda kv: -sum(kv[1].values())):
        tot = sum(c.values())
        print(f"  {arch:16s}: {c['pass']:4d}/{tot:4d} PASS | {dict(c)}", flush=True)

    # Bucket failures
    buckets: dict[tuple[str, str, str], list[str]] = collections.defaultdict(list)
    for r in all_res:
        if r["status"] in ("emit_failed", "renode_failed", "renode_crash"):
            buckets[(r["arch"], r["status"], _normalize_err(r["error"]))].append(r["device"])
    if buckets:
        print("\nTop Failure Buckets:", flush=True)
        for (arch, st, msg), devs in sorted(buckets.items(), key=lambda kv: -len(kv[1]))[:30]:
            sample = ", ".join(devs[:5])
            print(f"  [{len(devs):3d}] ({arch} / {st}) {msg}  e.g. [{sample}]", flush=True)

    if args.out_json:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(json.dumps(all_res, indent=2), encoding="utf-8")
        print(f"\nWrote detailed results to {args.out_json}", flush=True)

    if args.write_matrix:
        matrix_json = ROOT / "catalog" / "chips-renode-verified.json"
        matrix_md = ROOT / "docs" / "research" / "chips-renode-verified.md"
        compact = {
            "summary": {
                "total_unique_atdf_chips": len(all_res),
                "supported_isa_chips": supported_total,
                "renode_117_verified_pass": passed_total,
                "unsupported_isa_chips": by_status["unsupported_isa"],
                "failed_chips": supported_total - passed_total,
                "by_architecture": {
                    a: {"total": sum(c.values()), "pass": c["pass"], "failed": sum(c.values()) - c["pass"] - c["unsupported_isa"], "unsupported_isa": c["unsupported_isa"]}
                    for a, c in sorted(by_arch.items())
                },
            },
            "chips": [
                {
                    "device": r["device"],
                    "arch": r["arch"],
                    "family": r["family"],
                    "pack": r["pack"],
                    "status": r["status"],
                    "compile_mode": r.get("compile_mode", ""),
                    **({"error": r["error"]} if r.get("error") and r["status"] != "pass" else {}),
                }
                for r in all_res
            ],
        }
        matrix_json.write_text(json.dumps(compact, indent=2), encoding="utf-8")
        md_lines = [
            "# Microchip Silicon Fleet — MIT Renode 1.17 Live Verification Matrix",
            "",
            f"- **Total unique ATDF silicon parts scanned:** `{len(all_res):,}`",
            f"- **Supported ISA silicon parts:** `{supported_total:,}`",
            f"- **Verified live in MIT Renode 1.17:** **`{passed_total:,} / {supported_total:,}`** (`{100.0*passed_total/max(1,supported_total):.1f}%`)",
            f"- **Honest unsupported ISA (`33Axxx` dsPIC33AK):** `{by_status['unsupported_isa']}`",
            "",
            "| Architecture | Verified PASS | Total | Notes |",
            "|---|---:|---:|---|",
        ]
        for a, c in sorted(by_arch.items(), key=lambda kv: -sum(kv[1].values())):
            tot = sum(c.values())
            note = "Needs 32-bit dsPIC33A tlib core" if a in UNSUPPORTED_ARCHS else ("100% live" if c["pass"] == tot else f"{tot - c['pass']} failed")
            md_lines.append(f"| `{a}` | **{c['pass']}** | {tot} | {note} |")
        matrix_md.parent.mkdir(parents=True, exist_ok=True)
        matrix_md.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
        print(f"Wrote verified matrix to {matrix_json} and {matrix_md}", flush=True)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
