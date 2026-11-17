"""Owned debugger lifecycle; replacing a run invalidates its finish callback."""
import asyncio
import json
import hashlib
from pathlib import Path

import pytest
from aiohttp import web
from tools.pp_web import server
from tools.pp_renode.gdb import listener_script


@pytest.mark.parametrize('value',[0,65536,True,'3333',None])
def test_invalid_gdb_port_is_refused(value,tmp_path):
    with pytest.raises(ValueError):listener_script(value,tmp_path/'receipt')


def test_debug_revision_and_stale_finish_preserve_current_run(tmp_path,monkeypatch):
    class Session:
        engine='renode';dgi_port=None;qmp=None
        def __init__(self,board,elf,emit,**kw):self.elf=elf;self.revision=kw['revision'];self.trace_store=None;self.monitor=object();self.stopped=False;self.emit=emit
        async def start(self):pass
        async def release(self):pass
        async def start_gdb(self,port):return f'127.0.0.1:{port}'
        async def stop(self):self.stopped=True
    from tools.pp_renode import session as rs
    monkeypatch.setattr(server,'renode_available',lambda b:True)
    monkeypatch.setattr(rs,'RenodeSession',Session)
    state=server.App('ev29g58a',None,workspace=tmp_path/'workspace.json');state.emit=lambda m:None
    class Request:
        def __init__(self,query=None,data=None):self.query={'board':'ev29g58a',**(query or {})};self.data=data;self.content=self
        async def read(self,n):
            body=getattr(self,'_body',b'\x7fELF'+b'X'*20);self._body=body[n:];return body[:n]
        async def json(self):return self.data
    async def run():
        try:
            assert state.state()['debug_protocol']==1
            with pytest.raises(web.HTTPConflict):await state.firmware(Request(dict(debug='3333',board='other-board',revision='2')))
            for revision in ['0','16','bad']:
                with pytest.raises(web.HTTPBadRequest):await state.firmware(Request(dict(debug='3333',revision=revision)))
            result=json.loads((await state.firmware(Request(dict(debug='3333',revision='2')))).text)['debug'];twin=state.primary
            assert result['revision']==2 and result['engine']=='renode' and twin.session.revision==2
            first=twin.session;elf=Path(result['elf']);assert elf.is_file()
            await twin.lock.acquire()
            replay_state={'state':'newer recording'};twin.replaying=replay_state
            stale=asyncio.create_task(twin.run(elf,revision=2,expected_debug_token=result['token']))
            await asyncio.sleep(0)
            original=twin.debug_run;twin.debug_run={**original,'token':'1'*32};twin.lock.release()
            assert await stale is False and twin.session is first and not first.stopped
            assert twin.replaying is replay_state
            twin.debug_run=original
            assert not await twin.stop(expected_debug_token='0'*32)
            assert twin.session is first and not first.stopped
            newer=json.loads((await state.firmware(Request(dict(debug='3334',revision='2')))).text)['debug']
            assert newer['token']!=result['token'] and newer['elf']!=result['elf']
            assert first.stopped and elf.read_bytes()==b'\x7fELF'+b'X'*20
            first.emit(dict(type='status',state='stopped',code=1))
            assert twin.debug_run['token']==newer['token']
            with pytest.raises(web.HTTPConflict):await state.debug_finish(Request(data=dict(token=result['token'])))
            current=twin.session;assert not current.stopped
            done=await state.debug_finish(Request(data=dict(token=newer['token'])));assert done.status==200
            assert current.stopped and twin.session.revision==2 and twin.debug_run is None
            with pytest.raises(web.HTTPConflict):await state.debug_finish(Request(data=dict(token=newer['token'])))
            value=json.loads((await state.firmware(Request(dict(debug='3335',revision='2')))).text)['debug']
            Path(value['elf']).write_bytes(b'changed')
            with pytest.raises(web.HTTPConflict):await state.debug_finish(Request(data=dict(token=value['token'])))
            assert not twin.session.stopped
            done=await state.debug_finish(Request(data=dict(token=value['token'],action='stop')));assert done.status==200
            assert twin.session is None and twin.debug_run is None
            failed=json.loads((await state.firmware(Request(dict(debug='3338',revision='2')))).text)['debug']
            dead=twin.session;dead.emit(dict(type='status',state='stopped',code=9))
            assert twin.debug_run is None
            with pytest.raises(web.HTTPConflict):await state.debug_finish(Request(data=dict(token=failed['token'])))
            await asyncio.gather(*twin._session_cleanups)
            assert dead.stopped and twin.session is None
            twin.engine_choice='qemu'
            with pytest.raises(web.HTTPBadRequest):await state.firmware(Request(dict(debug='3336',revision='2')))
            twin.engine_choice=None
            stopped=[]
            class Broken(Session):
                async def start_gdb(self,port):raise RuntimeError('Endpoint incompatible')
                async def stop(self):stopped.append(True)
            monkeypatch.setattr(rs,'RenodeSession',Broken)
            monkeypatch.setattr(server,'Session',lambda *a,**kw:pytest.fail('Failed Renode debug setup must not fall back to QEMU'))
            assert await twin.run(elf,3337,revision=2) is False
            assert stopped and twin.session is None and twin.debug_run is None
        finally:await state.primary.stop()
    asyncio.run(run())


def test_unclaimed_ticket_expires_but_claimed_ticket_survives_lease(monkeypatch):
    from tools.pp_web.debug_launch import DebugLaunches
    class Twin:
        def __init__(self, token):self.debug_run=dict(token=token);self.stops=[];self.released=asyncio.Event()
        async def stop(self, *, expected_debug_token):
            self.stops.append(expected_debug_token)
            if (self.debug_run or {}).get('token') == expected_debug_token:self.debug_run=None
            self.released.set()
    async def run():
        loop=asyncio.get_running_loop();original=loop.call_later
        monkeypatch.setattr(loop,'call_later',lambda delay,*a,**kw:original(0.02 if delay==90 else delay,*a,**kw))
        launches=DebugLaunches();unclaimed=Twin('a'*32);claimed=Twin('b'*32)
        launches.reserve('a'*32,unclaimed,('one',));launches.reserve('b'*32,claimed,('two',))
        launches.upload('b'*32,claimed,('two',))['state']='ready';launches.claim('b'*32)
        await asyncio.wait_for(unclaimed.released.wait(),2)
        assert unclaimed.stops==['a'*32] and unclaimed.debug_run is None
        assert not claimed.stops and claimed.debug_run is not None
        with pytest.raises(web.HTTPConflict):launches.upload('a'*32,unclaimed,('one',))
        await launches.close()
        assert claimed.stops==['b'*32]
    asyncio.run(run())


def test_launch_tickets_cancel_before_prepare_during_start_and_after_lost_response(tmp_path, monkeypatch):
    entered = None
    hold = False
    sessions = []
    class Session:
        engine='renode';dgi_port=None;qmp=None
        def __init__(self, board, elf, emit, **kw):
            self.elf=elf;self.trace_store=None;self.monitor=object();self.stopped=False
            sessions.append(self)
        async def start(self):
            entered.set()
            if hold:await asyncio.Event().wait()
        async def start_gdb(self, port):return f'127.0.0.1:{port}'
        async def release(self):pass
        async def stop(self):self.stopped=True
    from tools.pp_renode import session as rs
    monkeypatch.setattr(server,'renode_available',lambda b:True)
    monkeypatch.setattr(rs,'RenodeSession',Session)
    app=server.App('ev29g58a',None,workspace=tmp_path/'workspace.json');app.emit=lambda m:None
    payload=b'\x7fELF'+b'Z'*20
    class Request:
        def __init__(self, token, *, action='stop', pending=True):
            self.token=token;self.content=self
            self.query=dict(board='ev29g58a',debug='3333',revision='2',debug_token=token)
            self.data=dict(token=token,board='ev29g58a',port=3333,revision=2,
                           elf_sha256=hashlib.sha256(payload).hexdigest(),action=action,pending=pending)
        async def read(self,n):
            body=getattr(self,'_body',payload);self._body=body[n:];return body[:n]
        async def json(self):return self.data
    async def run():
        nonlocal entered,hold
        entered=asyncio.Event()
        try:
            # Cancel overtakes prepare: a delayed request cannot resurrect it.
            early=Request('1'*32)
            assert (await app.debug_finish(early)).status==200
            with pytest.raises(web.HTTPConflict):await app.debug_prepare(early)
            with pytest.raises(web.HTTPConflict):await app.firmware(early)
            assert not sessions
            # Cancel while the actual launch operation is pending.
            during=Request('2'*32);await app.debug_prepare(during);hold=True
            upload=asyncio.create_task(app.firmware(during));await entered.wait()
            await app.debug_finish(during)
            await asyncio.gather(upload,return_exceptions=True)
            assert sessions[-1].stopped and app.primary.session is None
            # A response can be lost after success; ownership was known before it.
            hold=False;lost=Request('3'*32);await app.debug_prepare(lost)
            await app.firmware(lost);owned=sessions[-1]
            assert app.primary.debug_run['token']==lost.token
            await app.debug_finish(lost)
            assert owned.stopped and app.primary.session is None
            # Old cancellation cannot stop a newly launched or claimed engine.
            fresh=Request('4'*32);await app.debug_prepare(fresh);await app.firmware(fresh)
            await app.debug_claim(fresh);current=sessions[-1]
            await app.debug_finish(lost)
            assert not current.stopped and app.primary.debug_run['token']==fresh.token
            # A rejected upload and a cancellation queued behind the twin lock
            # must preserve the already claimed run.
            wrong=Request('5'*32);await app.debug_prepare(wrong);wrong.query['debug']='3334'
            with pytest.raises(web.HTTPConflict):await app.firmware(wrong)
            queued=Request('6'*32);await app.debug_prepare(queued)
            await app.primary.lock.acquire()
            waiting=asyncio.create_task(app.firmware(queued))
            while app.debug_launches.entries[queued.token]['task'] is None:await asyncio.sleep(0)
            cancelling=asyncio.create_task(app.debug_finish(queued));await asyncio.sleep(0)
            app.primary.lock.release()
            await cancelling;await asyncio.gather(waiting,return_exceptions=True)
            assert not current.stopped and app.primary.debug_run['token']==fresh.token
            # Expiry uses the same owned cleanup path; no client attach required.
            await app.debug_launches.cancel(fresh.token)
            assert current.stopped and app.primary.session is None
            assert app.state()['debug_launch_protocol']==1
        finally:
            for token in list(app.debug_launches.entries):await app.debug_launches.cancel(token)
            await app.primary.stop()
    asyncio.run(run())
