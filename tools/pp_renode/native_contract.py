"""Exact board selection and immutable identity of PP's separate native core."""
import hashlib
import os
from pathlib import Path
import platform

LIBRARY='translate-pp-armv6m-v2-le.so'
CONTRACT=2

def uses_armv6m(device,revision):
    return str(device).lower()=='pic32cm5164jh01048' and type(revision) is int and revision==2

def artifact(renode,device,revision):
    if not uses_armv6m(device,revision):return None
    system='win' if os.name=='nt' else 'osx' if platform.system()=='Darwin' else 'linux'
    arch='arm64' if platform.machine().lower() in ['arm64','aarch64'] else 'x64'
    folder=Path(renode).resolve().parent
    for path in [folder/'platform-lib'/(system+'-'+arch)/LIBRARY,folder/LIBRARY]:
        if path.is_file():
            return dict(architecture='pp-armv6m-v2',contract=CONTRACT,path=str(path),sha256=hashlib.sha256(path.read_bytes()).hexdigest())
    raise FileNotFoundError('Missing PP Cortex-M0+ native contract v2; run scripts/build_armv6m_core.py and install '+LIBRARY+' beside this runtime, then plan again')
