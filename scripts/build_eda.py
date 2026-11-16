# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Build the Rust EDA core (eda/) for this checkout.

    py scripts/build_eda.py            # the Python module -> tools/pp_eda/
    py scripts/build_eda.py --wasm     # and the browser build -> tools/pp_eda/_wasm/
    py scripts/build_eda.py --test     # and run cargo test first

The Python module is an abi3 wheel built by maturin (`pip install maturin`);
its one compiled file is unpacked next to tools/pp_eda/__init__.py, so the
checkout uses it without installing anything into the interpreter. The
wheel itself stays in the cargo target folder for anyone who wants to
`pip install` it. Without the module, tools/pp_web falls back to its
pure-Python export and checks.

The browser build needs `rustup target add wasm32-unknown-unknown` and
`cargo install wasm-bindgen-cli` at the version Cargo.lock names.
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
import uuid
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EDA = ROOT / 'eda'
OUT = ROOT / 'tools' / 'pp_eda'


def run(cmd, **kw):
    print('+', ' '.join(str(c) for c in cmd), flush=True)
    subprocess.run(cmd, check=True, **kw)


def target_dir():
    return Path(os.environ.get('CARGO_TARGET_DIR') or EDA / 'target')


def build_python(jobs):
    wheels = target_dir() / 'wheels'
    if wheels.exists():
        shutil.rmtree(wheels)
    run([sys.executable, '-m', 'maturin', 'build', '--release', '--jobs', str(jobs),
         '--manifest-path', str(EDA / 'crates' / 'py' / 'Cargo.toml'), '--out', str(wheels)])
    wheel = next(wheels.glob('pp_eda_native-*.whl'))
    with zipfile.ZipFile(wheel) as z:
        members = [n for n in z.namelist() if re.fullmatch(r'pp_eda_native[^/]*\.(pyd|so)', n) or
                   re.fullmatch(r'pp_eda_native/pp_eda_native[^/]*\.(pyd|so)', n)]
        if len(members) != 1:
            raise SystemExit(f'expected one native module in {wheel.name}, found {members}')
        target = OUT / Path(members[0]).name
        # Windows cannot overwrite a DLL an engine has loaded, but permits
        # renaming it. Existing engines keep that image; new ones load this
        # build. Keep a locked retired image until those engines exit.
        staged = target.with_name(target.name + '.new')
        staged.write_bytes(z.read(members[0]))
        retired_dir = OUT / '__pycache__'
        retired_dir.mkdir(exist_ok=True)
        retired = retired_dir / (target.name + '.' + uuid.uuid4().hex + '.retired')
        if target.exists():
            target.rename(retired)
        try:
            staged.replace(target)
        except OSError:
            if retired.exists():
                retired.rename(target)
            raise
        if retired.exists():
            try:
                retired.unlink()
            except PermissionError:
                print(f'Running engine retains {retired.name}; removable after it exits.')
    print(f'{wheel.name} -> {target.relative_to(ROOT)}')


def build_wasm(jobs):
    run(['cargo', 'build', '--release', '-j', str(jobs), '--target', 'wasm32-unknown-unknown', '-p', 'pp-eda-wasm'], cwd=EDA)
    wasm = target_dir() / 'wasm32-unknown-unknown' / 'release' / 'pp_eda_wasm.wasm'
    for kind in ('web', 'nodejs'):
        out = OUT / '_wasm' / kind
        if out.exists():
            shutil.rmtree(out)
        run(['wasm-bindgen', '--target', kind, '--out-dir', str(out), str(wasm)])
    print(f'pp_eda_wasm -> {(OUT / "_wasm").relative_to(ROOT)}')


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--wasm', action='store_true', help='also build the WebAssembly module')
    parser.add_argument('--test', action='store_true', help='run cargo test first')
    parser.add_argument('--jobs', type=int, default=8)
    args = parser.parse_args()
    if args.test:
        run(['cargo', 'test', '-j', str(args.jobs)], cwd=EDA)
    build_python(args.jobs)
    if args.wasm:
        build_wasm(args.jobs)


if __name__ == '__main__':
    main()
