"""Install the pinned embedded Python needed by Windows hardware supervision.

Uses the VSIX builder's runtime recipe. Creates a new runtime, or verifies an
unchanged one made by this helper; it never adopts/overwrites another runtime.
No probe operations, provider configuration or physical programming.
"""
from __future__ import annotations
import argparse,hashlib,json,os,ssl,subprocess,sys,tempfile,urllib.request,zipfile
from pathlib import Path,PurePosixPath

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
VERSION='3.12.10'
URL=f'https://www.python.org/ftp/python/{VERSION}/python-{VERSION}-embed-amd64.zip'
ARCHIVE_SHA256='4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3'
RECEIPT='pp-qualification-bootstrap.json'
def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()
def manifest(folder):
    return {p.relative_to(folder).as_posix():sha(p) for p in sorted(folder.rglob('*')) if p.is_file() and
        p.name!=RECEIPT and p.suffix!='.pyc' and '__pycache__' not in p.parts}
def validate_archive(archive,destination):
    if sha(archive)!=ARCHIVE_SHA256:raise ValueError('Pinned Python archive checksum mismatch')
    destination=Path(destination).resolve()
    with zipfile.ZipFile(archive) as z:
        for member in z.infolist():
            part=PurePosixPath(member.filename);target=(destination/Path(*part.parts)).resolve()
            if part.is_absolute() or '..' in part.parts or '\\' in member.filename or ':' in member.filename or destination not in target.parents:
                raise ValueError('Python archive member escapes the new runtime')
def verify_existing(destination,contract):
    path=destination/RECEIPT
    if not path.is_file():raise ValueError('Existing runtime has no bootstrap receipt; use a fresh checkout/runtime destination')
    r=json.loads(path.read_text(encoding='utf8'))
    if r.get('contract')!=contract or manifest(destination)!=r.get('files'):raise ValueError('Existing runtime differs from its receipt; no files were changed')
    return r
def install(destination=None,archive=None,cache=None):
    if os.name!='nt':raise ValueError('This bootstrap is for native Windows')
    from scripts import build_vsix as builder
    if builder.PYTHON!=VERSION:raise ValueError('VSIX Python version changed; review the bootstrap source pin')
    destination=Path(destination) if destination else ROOT/'vscode/engine/python'
    destination=destination.resolve();contract=dict(python=VERSION,url=URL,archive_sha256=ARCHIVE_SHA256,wheels=builder.WHEELS)
    if destination.name.lower()!='python':raise ValueError('Runtime destination must end in a python directory')
    if destination.exists() and not destination.is_dir():raise ValueError('Runtime destination is not a directory')
    if destination.exists() and any(destination.iterdir()):return verify_existing(destination,contract)
    cache=Path(cache) if cache else Path(tempfile.gettempdir())/'pp-qualification-downloads'
    if archive is None:
        cache.mkdir(parents=True,exist_ok=True);archive=cache/URL.rsplit('/',1)[1]
        if not archive.exists():
            import truststore
            context=truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            with urllib.request.urlopen(URL,context=context,timeout=60) as response,archive.open('xb') as f:
                while chunk:=response.read(1<<20):f.write(chunk)
    archive=Path(archive);validate_archive(archive,destination)
    # Reuse the packaging recipe with a checksum-verified upstream archive.
    builder.STAGE=destination.parent
    def pinned_fetch(url):
        if url!=URL:raise ValueError('Unexpected runtime download URL')
        return archive
    builder.fetch=pinned_fetch;builder.stage_python()
    python=destination/'python.exe'
    code="import sys,json,ctypes,aiohttp,serial,yaml;print(json.dumps({'version':list(sys.version_info[:3]),'prefix':sys.prefix,'imports':True}))"
    ran=subprocess.run([str(python),'-I','-c',code],capture_output=True,text=True,timeout=30,creationflags=subprocess.CREATE_NO_WINDOW)
    if ran.returncode:raise RuntimeError('Embedded runtime import check failed: '+ran.stderr[-2000:])
    smoke=json.loads(ran.stdout)
    if smoke['version']!=[3,12,10]:raise ValueError('Unexpected embedded Python version')
    r=dict(schema='pp-qualification-runtime/1',contract=contract,destination=str(destination),files=manifest(destination),smoke=smoke,hardware_tested=False)
    with (destination/RECEIPT).open('x',encoding='utf8') as f:json.dump(r,f,indent=2);f.write('\n')
    return r
def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--destination',type=Path,help='New runtime folder ending in python; default vscode/engine/python');ap.add_argument('--archive',type=Path);ap.add_argument('--cache',type=Path);a=ap.parse_args()
    try:r=install(a.destination,a.archive,a.cache)
    except (ValueError,RuntimeError) as exc:ap.error(str(exc))
    print(json.dumps(dict(ok=True,destination=r['destination'],contract=r['contract'],files=len(r['files']),hardware_tested=False)))
if __name__=='__main__':main()
