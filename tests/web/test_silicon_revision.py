"""A simulated board's revision is explicit, persistent and instance scoped."""
import json
import asyncio
from functools import wraps
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from tools.pp_web.server import App


def async_test(function):
    @wraps(function)
    def run(*args,**kwargs):return asyncio.run(function(*args,**kwargs))
    return run


def workspace(tmp_path, revision=None):
    path=tmp_path/'workspace.json'
    boards=[{'key':'b1','type':'ev29g58a','engine':'renode'},
            {'key':'b2','type':'ev29g58a','engine':'renode'}]
    if revision is not None:boards[0]['revision']=revision
    path.write_text(json.dumps({'version':3,'boards':boards,'selected':'b1','bench':{'parts':[],'wires':[]}}))
    return path


@async_test
async def test_choice_persists_only_on_one_board_and_default_can_be_restored(tmp_path):
    path=workspace(tmp_path);app=App(None,None,workspace=path);a,b=app.twins
    assert a.revision_message()==dict(revisions={'B0':1,'C0':2},revision_choice=None,revision_default=1,revision_running=None)
    a.running_engine='renode';a.elf=Path('fixture.elf');a.stop=AsyncMock();a.start=AsyncMock()
    await a.set_revision(2)
    a.stop.assert_awaited_once();a.start.assert_awaited_once_with(a.elf)
    saved=json.loads(path.read_text());assert saved['version']==4
    assert saved['boards'][0]['revision']==2 and 'revision' not in saved['boards'][1]
    again=App(None,None,workspace=path);assert again.twins[0].revision_choice==2
    assert b.revision_choice is None and again.twins[1].revision_choice is None
    await again.twins[0].set_revision(None)
    assert json.loads(path.read_text())['version']==3
    assert all('revision' not in row for row in json.loads(path.read_text())['boards'])


@async_test
@pytest.mark.parametrize('revision',[True,False,-1,0,15,16,2.5,'2',{},[]])
async def test_bad_revision_is_refused_without_mutation_or_restart(tmp_path,revision):
    path=workspace(tmp_path);app=App(None,None,workspace=path);t=app.twins[0]
    before=path.read_bytes();t.stop=AsyncMock();t.start=AsyncMock()
    with pytest.raises(ValueError,match='declared silicon revision'):await t.set_revision(revision)
    assert path.read_bytes()==before and t.revision_choice is None
    t.stop.assert_not_called();t.start.assert_not_called()


@pytest.mark.parametrize('revision',[True,'C0',15])
def test_invalid_saved_choice_is_not_silently_replaced_by_default(tmp_path,revision):
    path=workspace(tmp_path,revision);before=path.read_bytes()
    with pytest.raises(ValueError,match='declared silicon revision'):App(None,None,workspace=path)
    assert path.read_bytes()==before


@async_test
@pytest.mark.parametrize('field,value',[('debug_run',{'token':'owned'}),('debug_launch_token','pending'),('recording_since',1),('replaying',{'id':'replay'})])
async def test_revision_change_preserves_active_debug_or_recording(tmp_path,field,value):
    path=workspace(tmp_path);app=App(None,None,workspace=path);t=app.twins[0];setattr(t,field,value)
    before=path.read_bytes();t.stop=AsyncMock()
    with pytest.raises(ValueError,match='Disconnect the debugger'):await t.set_revision(2)
    assert path.read_bytes()==before and t.revision_choice is None;t.stop.assert_not_called()


@async_test
async def test_prepared_debug_ticket_keeps_revision_stable_until_cancelled(tmp_path):
    path=workspace(tmp_path);app=App(None,None,workspace=path);t=app.twins[0];before=path.read_bytes()
    app.debug_launches.reserve('a'*32,t,('exact-target',))
    try:
        with pytest.raises(ValueError,match='Disconnect the debugger'):await t.set_revision(2)
        assert t.revision_choice is None and path.read_bytes()==before
    finally:await app.debug_launches.close()
    await t.set_revision(2);assert t.revision_choice==2


@async_test
async def test_run_uses_saved_revision_but_explicit_debug_override_does_not_change_it(tmp_path):
    app=App(None,None,workspace=workspace(tmp_path,2));t=app.twins[0]
    t.pick_engine=lambda **kwargs:('renode',None);t._run_renode=AsyncMock(return_value=True)
    assert await t.run(Path('fixture.elf'));assert t._run_renode.call_args.kwargs['revision']==2
    assert await t.run(Path('fixture.elf'),revision=1);assert t._run_renode.call_args.kwargs['revision']==1
    assert t.revision_choice==2


@async_test
async def test_explicit_engine_choice_survives_and_revision_cannot_silently_fall_back(tmp_path):
    app=App(None,None,workspace=workspace(tmp_path,2));t=app.twins[0]
    t.pick_engine=lambda **kwargs:('qemu','fixture requires alternate engine')
    t._run_renode=AsyncMock();assert not await t.run(Path('fixture.elf'));t._run_renode.assert_not_called()
    t.stop=AsyncMock();t.start=AsyncMock();await t.set_engine('qemu')
    assert t.engine_choice=='qemu' and t.revision_choice==2
    with pytest.raises(ValueError,match='requires Renode'):await t.set_revision(1)
    assert t.engine_choice=='qemu' and t.revision_choice==2


@async_test
async def test_page_protocol_requires_a_board_and_explicit_revision_field(tmp_path):
    app=App(None,None,workspace=workspace(tmp_path))
    assert await app.request({'type':'revision','twin':'missing','revision':2})
    assert await app.request({'type':'revision','twin':'b1'})
    assert await app.request({'type':'revision','twin':'b1','revision':True})
    assert await app.request({'type':'revision','twin':'b1','revision':2}) is None
    state=app.state()['twins'];assert state[0]['revision_choice']==2 and state[1]['revision_choice'] is None


@async_test
async def test_constructor_failure_clears_the_running_revision(tmp_path,monkeypatch):
    from tools.pp_renode import session
    app=App(None,None,workspace=workspace(tmp_path,2));t=app.twins[0]
    def broken(*args,**kwargs):raise ValueError('invalid ELF fixture')
    monkeypatch.setattr(session,'RenodeSession',broken)
    t.pick_engine=lambda **kwargs:('renode',None)
    assert not await t.run(Path('fixture.elf'))
    assert t.running_engine is None and t.running_revision is None and t.session is None
    assert 'invalid ELF fixture' in t.engine_reason


@async_test
async def test_firmware_upload_consumes_a_fragmented_http_body(tmp_path,monkeypatch):
    from aiohttp.test_utils import TestClient,TestServer
    from tools.pp_web import server
    monkeypatch.setattr(server.Twin,'start',AsyncMock())
    run=AsyncMock(return_value=True);monkeypatch.setattr(server.Twin,'run',run)
    payload=b'\x7fELF'+bytes(range(256))*256
    async def fragmented():
        for offset in range(0,len(payload),3001):
            yield payload[offset:offset+3001]
            await asyncio.sleep(.001)
    webapp=server.make_app('ev29g58a',workspace=tmp_path/'workspace.json')
    async with TestClient(TestServer(webapp)) as client:
        response=await client.post('/api/firmware?twin=b1&name=streamed.elf',data=fragmented())
        assert response.status==200,await response.text()
        t=webapp['state'].twins[0]
        assert t.kept_elf.read_bytes()==payload
        uploaded=run.call_args.args[0];assert uploaded.read_bytes()==payload


@async_test
async def test_oversized_upload_is_refused_before_saving_or_running(tmp_path,monkeypatch):
    from aiohttp.test_utils import TestClient,TestServer
    from tools.pp_web import server
    monkeypatch.setattr(server.Twin,'start',AsyncMock())
    run=AsyncMock(return_value=True);monkeypatch.setattr(server.Twin,'run',run)
    payload=b'\x7fELF'+b'X'*server.MAX_ELF
    webapp=server.make_app('ev29g58a',workspace=tmp_path/'workspace.json')
    async with TestClient(TestServer(webapp)) as client:
        response=await client.post('/api/firmware?twin=b1&name=oversized.elf',data=payload)
        assert response.status==400
        run.assert_not_called();assert webapp['state'].twins[0].kept_elf is None
