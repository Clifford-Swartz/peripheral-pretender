# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Parallel live MIT Renode 1.17 verifier across ALL board packages in
tools/pp_web/boards/*/board.json.
"""

from __future__ import annotations

import argparse
import collections
import concurrent.futures
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

BOARDS_DIR = ROOT / "tools" / "pp_web" / "boards"


def _emit_one(args: tuple[str, str]) -> dict[str, Any]:
    bid, out_root = args
    from tools.pp_renode import platform
    try:
        plat = platform.generate(bid, Path(out_root) / bid)
        return {
            "board": bid,
            "status": "emitted",
            "repl": str(plat.repl),
            "models": [str(m.resolve()) for m in plat.models],
            "setup": list(plat.setup),
            "error": "",
        }
    except Exception as exc:
        return {
            "board": bid,
            "status": "emit_failed",
            "error": f"{type(exc).__name__}: {exc}"[:350],
        }


def _renode_chunk(items: list[dict[str, Any]], recycle_every: int = 40) -> list[dict[str, Any]]:
    from tools.pp_renode.host import Host
    from tools.pp_renode.run import _monitor_path

    def _new_host():
        h = Host()
        h.start()
        return h, set()

    h, loaded = _new_host()
    since_recycle = 0
    out: list[dict[str, Any]] = []
    try:
        for item in items:
            if item["status"] != "emitted":
                out.append(item)
                continue
            bid = item["board"]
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
                    o1 = h.execute(f'mach create "{bid}"')
                    o2 = h.execute(f"machine LoadPlatformDescription @{_monitor_path(Path(item['repl']))}")
                    o3 = "\n".join(h.execute(cmd) for cmd in item["setup"])
                    h.execute("mach clear")
                    since_recycle += 1
                    bad = [
                        ln.strip()
                        for ln in (o1 + "\n" + o2 + "\n" + o3).splitlines()
                        if "error" in ln.lower() or "exception" in ln.lower()
                    ]
                    if bad:
                        out.append({"board": bid, "status": "renode_failed", "error": " | ".join(bad[:2])[:350]})
                    else:
                        out.append({"board": bid, "status": "pass", "error": ""})
                    break
                except Exception as exc:
                    try:
                        h.close()
                    except Exception:
                        pass
                    h, loaded = _new_host()
                    since_recycle = 0
                    if attempt == 1:
                        out.append({"board": bid, "status": "renode_crash", "error": f"{type(exc).__name__}: {exc}"[:300]})
    finally:
        try:
            h.close()
        except Exception:
            pass
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--emit-workers", type=int, default=min(12, os.cpu_count() or 4))
    ap.add_argument("--renode-workers", type=int, default=6)
    args = ap.parse_args()

    boards = sorted(p.parent.name for p in BOARDS_DIR.glob("*/board.json"))
    t0 = time.time()
    print(f"[boards] Stage 1: generating Renode platforms for {len(boards)} boards ({args.emit_workers} workers)...", flush=True)
    with tempfile.TemporaryDirectory(prefix="pp_boards_") as td:
        with concurrent.futures.ProcessPoolExecutor(max_workers=args.emit_workers) as ex:
            emitted = list(ex.map(_emit_one, [(b, td) for b in boards], chunksize=8))

        to_load = [r for r in emitted if r["status"] == "emitted"]
        failed_emit = [r for r in emitted if r["status"] != "emitted"]
        n_rw = max(1, min(args.renode_workers, len(to_load)))
        print(f"[boards] Stage 2: live Renode 1.17 load of {len(to_load)} boards across {n_rw} workers ({time.time()-t0:.1f}s)...", flush=True)
        chunks = [to_load[i::n_rw] for i in range(n_rw)]
        loaded_res: list[dict[str, Any]] = []
        if to_load:
            with concurrent.futures.ProcessPoolExecutor(max_workers=n_rw) as ex:
                for ch in ex.map(_renode_chunk, chunks):
                    loaded_res.extend(ch)
        all_res = sorted(failed_emit + loaded_res, key=lambda r: r["board"])

    counts = collections.Counter(r["status"] for r in all_res)
    passed = counts["pass"]
    print(f"\n=== ALL-BOARDS VERIFICATION COMPLETE in {time.time()-t0:.1f}s ===", flush=True)
    print(f"Total boards: {len(all_res)} | LIVE PASS: {passed}/{len(all_res)} ({100.0*passed/max(1,len(all_res)):.1f}%) | {dict(counts)}", flush=True)
    failures = [r for r in all_res if r["status"] != "pass"]
    if failures:
        print("\nFailures:", flush=True)
        for f in failures[:25]:
            print(f"  {f['board']:32s} ({f['status']}): {f['error']}", flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
