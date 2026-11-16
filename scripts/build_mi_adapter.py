"""Build PP's isolated Windows GDB/MI adapter without changing C/C++'s adapter.

  py scripts/build_mi_adapter.py --work E:/pp-mi-build --cache E:/pp-mi-downloads

SDK, upstream revision, source patches and generated payload are hash checked.
Each build has new logs; installed payloads are immutable, with an atomic active
pointer for future sessions. Do not build/stage while a qualification job is live.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import uuid
import zipfile

ROOT = Path(__file__).resolve().parents[1]
PINS = ROOT / 'debug' / 'mi-engine' / 'pins.json'


def digest(p: Path, algorithm='sha256') -> str:
    h = hashlib.new(algorithm)
    with p.open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def encode(value) -> bytes:
    return (json.dumps(value, sort_keys=True, indent=2) + '\n').encode('utf8')


def download(pin, cache: Path, filename: str) -> Path:
    dest = cache / filename
    cache.mkdir(parents=True, exist_ok=True)
    if not dest.exists():
        temp = cache / (filename + '.' + uuid.uuid4().hex + '.part')
        with urllib.request.urlopen(pin['url'], timeout=120) as r, temp.open('xb') as f:
            shutil.copyfileobj(r, f)
        if digest(temp, 'sha512') != pin['sha512']:
            raise ValueError('Download SHA512 mismatch: ' + pin['url'])
        temp.rename(dest)
    if digest(dest, 'sha512') != pin['sha512']:
        raise ValueError('Cached SHA512 mismatch: ' + str(dest))
    return dest


def extract_checked(archive: Path, destination: Path) -> None:
    """Check cached tool bytes too; an archive hash alone cannot attest them."""
    with zipfile.ZipFile(archive) as z:
        for info in z.infolist():
            rel = Path(info.filename)
            if rel.is_absolute() or '..' in rel.parts:
                raise ValueError('Unexpected archive path')
            if info.is_dir():
                continue
            target = destination / rel
            expected = z.read(info)
            if target.exists():
                if target.is_symlink() or target.read_bytes() != expected:
                    raise ValueError('Cached build tool differs: ' + str(target))
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open('xb') as f:
                    f.write(expected)


def verify_payload(root: Path, manifest: dict) -> None:
    expected = set(manifest['files']) | {'manifest.json'}
    actual = {p.relative_to(root).as_posix() for p in root.rglob('*') if p.is_file()}
    if actual != expected or any(p.is_symlink() for p in root.rglob('*')):
        raise ValueError('Adapter payload file inventory differs')
    for rel, sha in manifest['files'].items():
        if digest(root / rel) != sha:
            raise ValueError('Adapter payload hash differs: ' + rel)


def install_payload(payload: Path, destination: Path, provenance: dict) -> dict:
    files = {p.relative_to(payload).as_posix(): digest(p)
             for p in sorted(payload.rglob('*')) if p.is_file()}
    data = dict(schema='pp-mi-adapter/1', contract_version=1, platform='win32-x64',
                entrypoint='OpenDebugAD7.exe', debug_type='pp-twin-mi',
                provenance=provenance, files=files)
    key = hashlib.sha256(encode(data)).hexdigest()
    manifest = dict(data, key=key)
    destination.mkdir(parents=True, exist_ok=True)
    target = destination / key
    if target.exists():
        if (target / 'manifest.json').read_bytes() != encode(manifest):
            raise ValueError('Immutable adapter manifest collision')
        verify_payload(target, manifest)
    else:
        temp = Path(tempfile.mkdtemp(prefix='.install-', dir=destination))
        shutil.copytree(payload, temp, dirs_exist_ok=True)
        (temp / 'manifest.json').write_bytes(encode(manifest))
        verify_payload(temp, manifest)
        temp.rename(target)
    selection = dict(schema='pp-mi-selection/1', key=key,
                     manifest_sha256=digest(target / 'manifest.json'))
    temp_pointer = destination / ('.active-' + uuid.uuid4().hex + '.json')
    temp_pointer.write_bytes(encode(selection))
    os.replace(temp_pointer, destination / 'active.json')
    return selection


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--work', type=Path, required=True)
    ap.add_argument('--cache', type=Path, required=True)
    ap.add_argument('--destination', type=Path, default=ROOT / 'vscode/debugAdapters/pp-mi')
    args = ap.parse_args()
    if sys.platform != 'win32':
        raise SystemExit('This pinned adapter build currently targets Windows x64 only')
    pins = json.loads(PINS.read_text('utf8'))
    if pins['schema'] != 'pp-mi-build-pins/1' or pins['contract_version'] != 1:
        raise ValueError('Unknown MI build contract')
    for name, sha in pins['patches'].items():
        if digest(PINS.parent / name) != sha:
            raise ValueError('Patch hash mismatch: ' + name)
    work = args.work.resolve()
    work.mkdir(parents=True, exist_ok=True)
    run = work / ('run-' + uuid.uuid4().hex)
    run.mkdir()
    commands = []
    git = shutil.which('git') or r'C:\Program Files\Git\cmd\git.exe'

    def command(argv, cwd=work, env=None, capture=False):
        argv = list(map(str, argv))
        log = run / ('command-%02d.log' % len(commands))
        print(' '.join(argv[:4]), flush=True)
        with log.open('xb') as f:
            result = subprocess.run(argv, cwd=cwd, env=env, stdout=f, stderr=subprocess.STDOUT)
        commands.append(dict(argv=argv, cwd=str(cwd), exit_code=result.returncode,
                             log=str(log), log_sha256=digest(log)))
        if result.returncode:
            raise RuntimeError(f'Command failed ({result.returncode}); see {log}')
        return log.read_text('utf8', errors='replace').strip() if capture else None

    receipt = dict(schema='pp-mi-build/1', ok=False, pins_sha256=digest(PINS), commands=commands)
    try:
        source = work / 'source'
        if not source.exists():
            command([git, 'clone', '--no-checkout', pins['upstream_url'], source])
            command([git, '-c', 'core.autocrlf=false', 'checkout', '--detach', pins['upstream_commit']], source)
        head = command([git, 'rev-parse', 'HEAD'], source, capture=True)
        if head != pins['upstream_commit']:
            raise ValueError('Source checkout does not match pinned commit')
        status = command([git, 'status', '--porcelain', '--untracked-files=all'], source, capture=True)
        if not status:
            for name in pins['patches']:
                command([git, 'apply', '--ignore-space-change', PINS.parent / name], source)
        # Only our declared files may differ. Git's attributes can select CRLF;
        # normalize these exact patched sources before checking their identity.
        changed = command([git, 'diff', '--name-only', 'HEAD'], source, capture=True).splitlines()
        untracked = command([git, 'ls-files', '--others', '--exclude-standard'], source, capture=True).splitlines()
        if set(changed + untracked) != set(pins['patched_sources']):
            raise ValueError('Unexpected or missing source changes: ' + repr(changed + untracked))
        for rel, sha in pins['patched_sources'].items():
            p = source / rel
            normalized = p.read_text('utf-8-sig').replace('\r\n', '\n').encode('utf8')
            if hashlib.sha256(normalized).hexdigest() != sha:
                raise ValueError('Patched source hash mismatch: ' + rel)
            if p.read_bytes() != normalized:
                p.write_bytes(normalized)
        sdkzip = download(pins['sdk'], args.cache, 'sdk-' + pins['sdk']['version'] + '-win-x64.zip')
        ilzip = download(pins['ilasm'], args.cache, 'ilasm-' + pins['ilasm']['version'] + '.nupkg')
        sdk, il = work / 'dotnet-sdk', work / 'ilasm8'
        extract_checked(sdkzip, sdk)
        extract_checked(ilzip, il)
        env = dict(os.environ, DOTNET_ROOT=str(sdk), DOTNET_CLI_HOME=str(work / 'dotnet-home'),
                   DOTNET_CLI_TELEMETRY_OPTOUT='1', NUGET_PACKAGES=str(work / 'nuget-packages'))
        env['PATH'] = str(sdk) + os.pathsep + env['PATH']
        dotnet = sdk / 'dotnet.exe'
        config = work / 'NuGet.Config'
        expected_config = b'<configuration><packageSources><clear/><add key="nuget.org" value="https://api.nuget.org/v3/index.json"/></packageSources></configuration>\n'
        config.write_bytes(expected_config)
        ilflag = '-p:ILAsmFileLocation=' + (il / 'runtimes/win-x64/native/ilasm.exe').as_posix()
        command([dotnet, 'build', 'src/MIDebugEngine-Unix.sln', '-c', 'Release', '--configfile', config,
                 '-m:1', ilflag, '--verbosity', 'minimal'], source, env)
        payload = run / 'payload'
        command([dotnet, 'publish', 'src/OpenDebugAD7/OpenDebugAD7.csproj', '-c', 'Release', '-r', 'win-x64',
                 '--self-contained', 'true', '--output', payload, '--configfile', config,
                 '-m:1', ilflag, '--verbosity', 'minimal'], source, env)
        generic = source / 'bin/Release/vscode'
        for p in generic.iterdir():
            if p.is_file() and (not (payload / p.name).exists() or p.name in ('Microsoft.MICore.dll', 'Microsoft.MIDebugEngine.dll')):
                shutil.copy2(p, payload / p.name)
        shutil.copy2(source / 'License.txt', payload / 'MIEngine.LICENSE.txt')
        shutil.copy2(source / 'ThirdPartyNotices.txt', payload / 'MIEngine.ThirdPartyNotices.txt')
        for license_file in (source / 'DependencyLicenses').glob('*.txt'):
            dest = payload / 'LICENSES' / license_file.name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(license_file, dest)
        # Preserve the runtime's own full notices, not just MIEngine's excerpt.
        for name in ('LICENSE.TXT', 'THIRD-PARTY-NOTICES.TXT'):
            shutil.copy2(work / 'nuget-packages/microsoft.netcore.app.runtime.win-x64/8.0.34' / name,
                         payload / 'LICENSES' / ('dotnet-' + name))
        shutil.copy2(payload / 'cppdbg.ad7Engine.json', payload / 'pp-twin-mi.ad7Engine.json')
        provenance = dict(upstream_commit=head, pins_sha256=digest(PINS), builder_sha256=digest(Path(__file__)), patches=pins['patches'],
                          patched_sources=pins['patched_sources'], sdk=pins['sdk'], ilasm=pins['ilasm'])
        receipt['selection'] = install_payload(payload, args.destination.resolve(), provenance)
        receipt['ok'] = True
    finally:
        (run / 'receipt.json').write_bytes(encode(receipt))
        print('Receipt: ' + str(run / 'receipt.json'), flush=True)


if __name__ == '__main__':
    main()
