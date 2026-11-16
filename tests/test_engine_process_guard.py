"""Real Windows child lifetime, without touching an emulator or user process."""
import ctypes
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


@pytest.mark.skipif(os.name != 'nt', reason='Windows process job contract')
@pytest.mark.parametrize('abrupt', [False, True])
def test_engine_death_releases_its_descendant_by_process_handle(tmp_path, abrupt):
    from ctypes import wintypes as w
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.OpenProcess.argtypes=[w.DWORD,w.BOOL,w.DWORD];kernel.OpenProcess.restype=w.HANDLE
    kernel.WaitForSingleObject.argtypes=[w.HANDLE,w.DWORD];kernel.WaitForSingleObject.restype=w.DWORD
    kernel.TerminateProcess.argtypes=[w.HANDLE,w.UINT];kernel.CloseHandle.argtypes=[w.HANDLE]
    source='''import json,subprocess,sys
from tools.pp_web.process_guard import install,status
first=install();assert install()==first
nested="import subprocess,sys,time; leaf=subprocess.Popen([sys.executable,'-c','import time; time.sleep(120)']); print(leaf.pid,flush=True); time.sleep(120)"
child=subprocess.Popen([sys.executable,'-c',nested],stdout=subprocess.PIPE,text=True)
grandchild=int(child.stdout.readline())
print(json.dumps(dict(children=[child.pid,grandchild],guard=status())),flush=True)
sys.stdin.readline()
'''
    parent=subprocess.Popen([sys.executable,'-X','utf8','-c',source],cwd=Path(__file__).resolve().parents[1],
                            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    handles=[]
    try:
        data=json.loads(parent.stdout.readline());assert data['guard']['active']
        assert data['guard']['kind']=='windows-job' and data['guard']['owner_pid']==parent.pid
        for pid in data['children']:
            handle=kernel.OpenProcess(0x100001,False,pid)  # SYNCHRONIZE | PROCESS_TERMINATE
            assert handle;handles.append(handle)
        if abrupt:parent.kill()
        else:parent.stdin.write('\n');parent.stdin.flush()
        parent.wait(timeout=10)
        if not abrupt:assert parent.returncode==0,parent.stderr.read()
        for handle in handles:
            assert kernel.WaitForSingleObject(handle,5000)==0,'Owned descendant survived engine exit'
    finally:
        if parent.poll() is None:parent.kill();parent.wait(timeout=5)
        for handle in handles:
            if kernel.WaitForSingleObject(handle,0)!=0:kernel.TerminateProcess(handle,1)
            kernel.CloseHandle(handle)
