"""Real MCP stdio workflow against the same HTTP/WebSocket backend as the editor."""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import urllib.request
import zipfile

import aiohttp
import anyio
import pytest
from mcp import ClientSession
from mcp.client.stdio import stdio_client
from test_mcp_server import server_params,field,PROJECT_ROOT


@pytest.fixture
def design_engine(tmp_path):
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    env={**os.environ,'PP_WEB_ENGINES':str(tmp_path/'engines'),'PP_WEB_BENCH_DIR':str(tmp_path/'bench')}
    process=subprocess.Popen([sys.executable,'-m','tools.pp_web','--port',str(port)],cwd=PROJECT_ROOT,env=env,
                             stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                             creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
    url=f'http://127.0.0.1:{port}'
    try:
        deadline=time.monotonic()+20
        while True:
            assert process.poll() is None,'test engine exited'
            try:
                with urllib.request.urlopen(url+'/api/project',timeout=1) as response:json.load(response)
                break
            except OSError:
                assert time.monotonic()<deadline;time.sleep(.1)
        yield url,env
    finally:
        if os.name=='nt':subprocess.run(['taskkill','/T','/F','/PID',str(process.pid)],capture_output=True)
        else:process.terminate()
        process.wait(timeout=10)


def test_complete_design_workflow_over_stdio_and_ui_broadcasts(design_engine,tmp_path):
    url,env=design_engine
    async def scenario():
        params=server_params();params.env.update({**{k:env[k] for k in ('PP_WEB_ENGINES','PP_WEB_BENCH_DIR')},'PP_BENCH_URL':url})
        with anyio.fail_after(60):
            async with aiohttp.ClientSession() as http,stdio_client(params) as streams:
                async with http.ws_connect(url+'/ws') as websocket,ClientSession(*streams) as client:
                    await client.initialize()
                    async def call(name,arguments={},error=None):
                        result=await client.call_tool(name,arguments)
                        if error is not None:
                            assert field(result,'isError');assert error in result.content[0].text;return
                        assert not field(result,'isError'),result.content
                        return field(result,'structuredContent')
                    status=await call('project_status');assert status['component_count']==0 and status['engine']==url
                    catalog=await call('circuit_catalog');assert any(p['type']=='resistor' for p in catalog['parts'])
                    r1=await call('circuit_add_part',{'part_type':'resistor','ref':'R1','properties':{'ohms':1000}})
                    cid=r1['component']['id']
                    # The user's editor observes the exact same new identity.
                    for _ in range(10):
                        message=await websocket.receive_json(timeout=3)
                        if message.get('type')=='bench' and message['project']['components']:
                            assert message['project']['components'][0]['id']==cid;break
                    else:raise AssertionError('part edit was not broadcast')
                    await call('circuit_add_part',{'part_type':'resistor','ref':'R2','properties':{'ohms':2000}})
                    await call('circuit_add_part',{'part_type':'resistor','ref':'R1'},error='already exists')
                    await call('circuit_update_part',{'component':'R1','properties':{'ohms':2200}})
                    await call('circuit_update_part',{'component':'R1','properties':{'bad':1}},error='unknown part property')
                    await call('circuit_move',{'component':'R1','x':120,'y':80})
                    await call('project_status',{'limit':101},error='limit must')
                    component=await call('project_component',{'component':'R1','pin_query':'a','limit':1})
                    assert component['id']==cid and component['properties']['ohms']==2200 and component['circuit_at']==[120,80]
                    connected=await call('circuit_connect',{'a':'R1.a','b':'R2.a'})
                    wire=connected['connections'][0]['id']
                    nets=await call('project_net');net=nets['nets']['items'][0]['id']
                    members=await call('project_net',{'net':net});assert members['members']['total']==2 and members['wires']['total']==1
                    await call('circuit_history',{'action':'undo'});assert (await call('project_net'))['nets']['total']==0
                    await call('circuit_history',{'action':'redo'})
                    await call('circuit_disconnect',{'connection':wire})
                    await call('circuit_connect',{'a':'R1.a','b':'R2.a'})
                    await call('pcb_outline',{'width_mm':50,'height_mm':40})
                    fp=await call('pcb_footprints',{'component':'R1'});assert fp['footprints']['items'][0]['id']=='R_0805_2012Metric'
                    geometry=await call('pcb_footprints',{'footprint':'R_0805_2012Metric','limit':1});assert geometry['pads']['next_offset']==1
                    for ref,x in [('R1',10),('R2',30)]:
                        await call('pcb_assign_footprint',{'component':ref,'footprint':'R_0805_2012Metric'})
                        await call('pcb_place',{'component':ref,'x_mm':x,'y_mm':15,'rotation':0})
                    comp=await call('project_component',{'component':'R1'});assert comp['circuit_at']==[120,80] and comp['pcb_at_mm']==[10,15]
                    a=next(p['pad_mm'] for p in comp['pins']['items'] if p['number']=='a')
                    comp2=await call('project_component',{'component':'R2'});b=next(p['pad_mm'] for p in comp2['pins']['items'] if p['number']=='a')
                    await call('pcb_route',{'a':'R1.a','b':'R2.b'},error='same circuit net')
                    routed=await call('pcb_route',{'a':'R1.a','b':'R2.a','waypoints':[[a[0],10],[b[0],10]],'layers':['F.Cu','B.Cu','F.Cu']})
                    rid=routed['routes_added'][0]['id']
                    assert routed['routes_added'][0]['layers']==['F.Cu','B.Cu','F.Cu']
                    routes=await call('pcb_routes',{'limit':1});assert routes['routes']['items'][0]['id']==rid
                    checks=await call('pcb_checks');assert checks['ready'] and checks['unrouted']==0 and checks['issues']['total']==0
                    out=tmp_path/'manufacturing.zip'
                    saved=await call('pcb_export',{'output_path':str(out),'mode':'fabrication'})
                    assert saved['ready'] and saved['sha256']==hashlib.sha256(out.read_bytes()).hexdigest()
                    assert saved['project_id']==status['project_id']
                    assert 'bytes' in saved and len(json.dumps(saved))<4000
                    with zipfile.ZipFile(out) as archive:
                        assert archive.testzip() is None
                        assert json.loads(archive.read('export-report.json'))['via_count']==2
                    await call('pcb_export',{'output_path':str(out)},error='already exists')
                    await call('pcb_export',{'output_path':str(out),'mode':'review','overwrite':True})
                    with zipfile.ZipFile(out) as archive:assert json.loads(archive.read('export-report.json'))['mode']=='review'
                    await call('pcb_remove_route',{'route':rid})
                    assert (await call('pcb_checks'))['unrouted']==1
                    bad=tmp_path/'blocked.zip'
                    await call('pcb_export',{'output_path':str(bad),'mode':'fabrication'},error='unrouted')
                    assert not bad.exists()
                    await call('circuit_remove_part',{'component':'R2'})
                    final=await call('project_status');assert final['component_count']==1 and final['connection_count']==0
                    assert (await call('project_component',{'component':'R1'}))['id']==cid
    anyio.run(scenario)


def test_engine_discovery_prefers_the_configured_workspace(monkeypatch,tmp_path):
    from tools.pp_mcp.bench import Bench
    engines=tmp_path/'engines';engines.mkdir();desired=tmp_path/'bench'
    matching=engines/'older.json';newer=engines/'newer.json'
    matching.write_text(json.dumps({'url':'http://127.0.0.1:1','workspace':str(desired/'workspace.json')}))
    newer.write_text(json.dumps({'url':'http://127.0.0.1:2','workspace':str(tmp_path/'other.json')}))
    os.utime(matching,(10,10));os.utime(newer,(20,20))
    monkeypatch.setenv('PP_WEB_ENGINES',str(engines));monkeypatch.setenv('PP_WEB_BENCH_DIR',str(desired))
    bench=Bench();monkeypatch.setattr(bench,'_alive',lambda url:True)
    assert bench._announced()=='http://127.0.0.1:1'
    assert newer.exists()
    monkeypatch.delenv('PP_WEB_BENCH_DIR');assert bench._announced()=='http://127.0.0.1:2'


def test_pin_resolution_rejects_ambiguous_names():
    from tools.pp_mcp.design import _pin,ToolError
    data={'power_ports':[],'components':[{'ref':'U1','pins':[
        {'id':'one','number':'1','name':'VDD'},{'id':'two','number':'2','name':'VDD'}]}]}
    with pytest.raises(ToolError,match='ambiguous'):_pin(data,'U1.VDD')
    assert _pin(data,'U1.1')=='one' and _pin(data,'two')=='two'
