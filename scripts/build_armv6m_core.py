"""Build the pinned PP Cortex-M0+ native contract without replacing stock cores.

python scripts/build_armv6m_core.py DEST [--install RENODE_DIR]
Re-enter DEST to rebuild the same reviewed source; changed sources fail closed.
"""
from __future__ import annotations
import argparse,hashlib,json,os,platform,shutil,subprocess,uuid
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
INFRA='066a7f13c052215632d469c995c89aea37c573b1'
TLIB='167decf9129758829762e582939128c0694e90d6'
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def main():
 ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('destination',type=Path);ap.add_argument('--install',type=Path)
 ap.add_argument('--contract',type=int,choices=[1,2],default=2,help='Reviewed source contract; v1 remains reproducible with its original library name')
 ap.add_argument('--infrastructure-source',default='https://github.com/renode/renode-infrastructure.git');ap.add_argument('--tlib-source',default='https://github.com/antmicro/tlib.git');ap.add_argument('--softfloat-source',default='https://github.com/antmicro/berkeley-softfloat-3.git')
 ap.add_argument('--cmake',default=shutil.which('cmake'));ap.add_argument('--compiler');ap.add_argument('--make');ap.add_argument('--jobs',type=int,default=4)
 args=ap.parse_args()
 PATCH=ROOT/('renode/armv6m/contract-v%d.patch'%args.contract)
 LIBRARY='translate-pp-armv6m-le.so' if args.contract==1 else 'translate-pp-armv6m-v2-le.so'
 if not args.cmake or not 1<=args.jobs<=32:ap.error('CMake and1..32 build jobs are required')
 dest=args.destination.resolve();dest.mkdir(parents=True,exist_ok=True);logs=dest/'receipts';logs.mkdir(exist_ok=True);token=uuid.uuid4().hex
 infra=dest/'infrastructure';tlib=infra/'src/Emulator/Cores/tlib';git=shutil.which('git')
 if not git:ap.error('Git is required')
 expected=dict(infrastructure_commit=INFRA,tlib_commit=TLIB,patch_sha256=sha(PATCH),contract=args.contract,library=LIBRARY)
 state=dest/'source-contract.json';commands=[]
 def run(command,cwd=dest):
  result=subprocess.run([str(x) for x in command],cwd=cwd,capture_output=True,timeout=900)
  log=logs/(token+'-%02d.log'%len(commands))
  with log.open('xb') as f:f.write(result.stdout+result.stderr)
  commands.append(dict(command=[str(x) for x in command],cwd=str(cwd),exit=result.returncode,log=str(log),sha256=sha(log)))
  print(json.dumps(dict(step=len(commands),exit=result.returncode,log=str(log))),flush=True)
  if result.returncode:raise RuntimeError('Command failed; see '+str(log))
  return result.stdout
 def checkout(url,folder,commit,sparse=None):
  run([git,'clone','--filter=blob:none','--no-checkout',url,folder]);run([git,'config','core.autocrlf','false'],folder)
  if sparse:run([git,'sparse-checkout','set','--cone',sparse],folder)
  run([git,'checkout','--detach',commit],folder)
 if state.exists():
  if json.loads(state.read_text())!=expected:raise ValueError('Source contract changed; use a fresh destination')
 else:
  if infra.exists():raise ValueError('Incomplete/unreviewed source checkout; use a fresh destination')
  checkout(args.infrastructure_source,infra,INFRA,'src/Emulator/Cores')
  if tlib.exists():tlib.rmdir()  # Empty gitlink only; never recursive.
  checkout(args.tlib_source,tlib,TLIB)
  run([git,'-c','protocol.file.allow=always','-c','submodule.softfloat-3.url='+args.softfloat_source,'submodule','update','--init','softfloat-3'],tlib)
  run([git,'apply','--check',PATCH],tlib);run([git,'apply',PATCH],tlib)
  with state.open('x',encoding='utf8') as f:json.dump(expected,f,indent=2)
 for folder,commit in [(infra,INFRA),(tlib,TLIB)]:
  if run([git,'rev-parse','HEAD'],folder).decode().strip()!=commit:raise ValueError('Source pin changed; use a fresh destination')
 # The full diff is the reviewed patch, including the exact three file set.
 diff=run([git,'diff','--binary','--full-index'],tlib)
 if diff!=PATCH.read_bytes():raise ValueError('Native source differs from reviewed contract')
 host_arch='aarch64' if platform.machine().lower() in ['arm64','aarch64'] else 'i386'
 build=dest/'build';command=[args.cmake,'-S',infra/'src/Emulator/Cores','-B',build,'-G','MinGW Makefiles' if os.name=='nt' else 'Unix Makefiles','-DTARGET_ARCH=arm-m','-DTARGET_WORD_SIZE=32','-DCMAKE_BUILD_TYPE=Release','-DHOST_ARCH='+host_arch]
 if args.compiler:command.append('-DCMAKE_C_COMPILER='+args.compiler)
 if args.make:command.append('-DCMAKE_MAKE_PROGRAM='+args.make)
 run(command);run([args.cmake,'--build',build,'-j'+str(args.jobs)])
 core=dest/'cores'/LIBRARY;core.parent.mkdir(exist_ok=True);shutil.copy2(build/'tlib/translate-arm-m-le.so',core)
 installed=None
 if args.install:
  rid=('win' if os.name=='nt' else 'osx' if platform.system()=='Darwin' else 'linux')+'-'+('arm64' if platform.machine().lower() in ['arm64','aarch64'] else 'x64')
  folder=args.install.resolve()/'platform-lib'/rid
  if not (folder/'translate-arm-m-le.so').is_file():raise ValueError('Install only beside an existing matching stock arm-m core')
  installed=folder/LIBRARY
  if installed.exists():
   if sha(installed)!=sha(core):raise ValueError('Existing PP core differs; use a fresh runtime copy')
  else:
   with installed.open('xb') as f:f.write(core.read_bytes())
 report=dict(ok=True,contract=expected,artifact=dict(path=str(core),sha256=sha(core)),installed=str(installed) if installed else None,stock_library_replaced=False,commands=commands)
 with (logs/(token+'.json')).open('x',encoding='utf8') as f:json.dump(report,f,indent=2)
 print(json.dumps(dict(ok=True,artifact=str(core),sha256=sha(core),receipt=str(logs/(token+'.json')))))
if __name__=='__main__':main()
