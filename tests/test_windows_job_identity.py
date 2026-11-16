"""Actual process handles: an exit race is distinct from denied live inspection."""
import ctypes
import importlib.util
from pathlib import Path
import subprocess
import sys

import pytest

pytestmark=pytest.mark.skipif(sys.platform!='win32',reason='Windows process-handle contract')
ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('pp_windows_job',ROOT/'vscode/hardware-worker/windows_job.py')
job=importlib.util.module_from_spec(spec);spec.loader.exec_module(job)


@pytest.fixture
def owned():
    child=subprocess.Popen([sys.executable,'-c','import time;time.sleep(30)'],
        stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW)
    try:yield child
    finally:
        if child.poll() is None:child.kill()
        child.wait(timeout=5)


class Fault:
    def __init__(self,child,api,error,exits=False,failed_wait=False):
        self.raw=job.api();self.child=child;self.api=api;self.error=error
        self.exits=exits;self.failed_wait=failed_wait;self.opens=[];self.waits=[];self.closed=[]
    def __getattr__(self,name):
        fn=getattr(self.raw,name)
        def call(*args):
            if name==self.api:
                if self.exits:self.child.kill();self.child.wait(timeout=5)
                ctypes.set_last_error(self.error);return 0
            if name=='WaitForSingleObject':
                self.waits.append((int(args[0]),args[1]))
                if self.failed_wait and len(self.waits)>1:
                    ctypes.set_last_error(6);return 0xffffffff
            if name=='CloseHandle':self.closed.append(int(args[0]))
            result=fn(*args)
            if name=='OpenProcess' and result:self.opens.append(int(result))
            return result
        return call


@pytest.mark.parametrize('api',['GetProcessTimes','QueryFullProcessImageNameW'])
@pytest.mark.parametrize('error',[5,31])
def test_exit_during_metadata_query_is_confirmed_on_the_same_handle(owned,api,error):
    k=Fault(owned,api,error,exits=True)
    assert job.identity(k,owned.pid) is None
    assert len(k.opens)==1 and k.closed==k.opens
    assert len(k.waits)==2 and all(handle==k.opens[0] for handle,_ in k.waits)
    assert 0<k.waits[-1][1]<=100


@pytest.mark.parametrize('api',['GetProcessTimes','QueryFullProcessImageNameW'])
@pytest.mark.parametrize('error',[5,31])
def test_live_metadata_failure_stays_unconfirmed_and_names_the_api(owned,api,error):
    k=Fault(owned,api,error)
    with pytest.raises(OSError) as caught:job.identity(k,owned.pid)
    assert caught.value.winerror==error
    assert api in str(caught.value) and str(owned.pid) in str(caught.value)
    assert owned.poll() is None
    assert len(k.opens)==1 and k.closed==k.opens
    assert len(k.waits)==2 and all(handle==k.opens[0] for handle,_ in k.waits)
    assert caught.value.process_wait_state==258


def test_denied_open_without_a_handle_cannot_claim_exit(owned):
    k=Fault(owned,'OpenProcess',5)
    with pytest.raises(OSError) as caught:job.identity(k,owned.pid)
    assert caught.value.winerror==5 and 'OpenProcess' in str(caught.value)
    assert not k.opens and not k.waits and not k.closed and owned.poll() is None


def test_failed_exit_wait_preserves_the_original_metadata_failure(owned):
    k=Fault(owned,'QueryFullProcessImageNameW',5,failed_wait=True)
    with pytest.raises(OSError) as caught:job.identity(k,owned.pid)
    assert caught.value.winerror==5 and caught.value.process_wait_state==0xffffffff
    assert k.closed==k.opens and owned.poll() is None


def test_normal_live_identity_remains_stable(owned):
    k=job.api();first=job.identity(k,owned.pid);second=job.identity(k,owned.pid)
    assert first==second and first['pid']==owned.pid and first['birth'].isdigit()
    assert first['name'].casefold()==Path(sys.executable).name.casefold() and owned.poll() is None
