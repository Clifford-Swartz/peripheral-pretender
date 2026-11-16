"""Export snapshots, interlocks, units, masks, drills and native download API."""
from copy import deepcopy
import asyncio
import io
import json
import zipfile
import pytest
from aiohttp.test_utils import TestClient,TestServer
from tools.pp_web import pcb_export,pcb
from tools.pp_web.server import make_app
from test_pcb_routing import setup,request,route_a,route_b


def complete(tmp_path):
    app=setup(tmp_path)
    assert request(app,'route',**route_a(app)) is None
    assert request(app,'route',**route_b(app,True)) is None
    return app


def archive(raw):return zipfile.ZipFile(io.BytesIO(raw))


def test_export_complete_board_and_preserve_source(tmp_path):
    app=complete(tmp_path);doc=app.project_document();before=deepcopy(doc)
    raw,name,report=pcb_export.build(doc)
    assert doc==before and name.endswith('-manufacturing.zip')
    assert report['ready'] and report['mode']=='fabrication' and report['via_count']==2
    z=archive(raw)
    assert set(z.namelist())=={'F_Cu.gtl','B_Cu.gbl','F_Mask.gts','B_Mask.gbs','F_Paste.gtp','F_SilkS.gto','Edge_Cuts.gm1','PTH.drl','placement.csv','export-report.json','README.txt'}
    for file in ['F_Cu.gtl','B_Cu.gbl','F_Mask.gts','B_Mask.gbs','F_Paste.gtp','F_SilkS.gto','Edge_Cuts.gm1']:
        text=z.read(file).decode();assert '%MOMM*%' in text and text.strip().endswith('M02*')
    assert '%TF.FileFunction,Copper,L1,Top' in z.read('F_Cu.gtl').decode()
    assert 'TF.FileFunction,Copper,L2,Bot' in z.read('B_Cu.gbl').decode()
    assert '%TF.FilePolarity,Negative' in z.read('F_Mask.gts').decode()
    assert '%TF.FilePolarity,Negative' in z.read('B_Mask.gbs').decode()
    assert 'TF.FileFunction,Paste,Top' in z.read('F_Paste.gtp').decode()
    assert z.read('PTH.drl').decode().splitlines()[:3]==['M48',';TYPE=PLATED','METRIC']
    assert z.read('PTH.drl').decode().count('T01C0.300000')==1
    assert 'X19.087500Y32.000000' in z.read('PTH.drl').decode()
    assert 'X19.087500Y20.000000' in z.read('PTH.drl').decode()
    assert len(json.loads(z.read('export-report.json'))['file_sha256'])==9


def test_incomplete_blocked_and_review_clearly_marked(tmp_path):
    app=setup(tmp_path);doc=app.project_document()
    with pytest.raises(ValueError,match='unrouted'):pcb_export.build(doc)
    raw,name,report=pcb_export.build(doc,'review')
    assert name.startswith('REVIEW-') and not report['ready']
    assert b'DO NOT ORDER' in archive(raw).read('README.txt')
    assert report['unrouted']==2


def test_missing_footprints_and_bad_outline_are_reported(tmp_path):
    app=setup(tmp_path);cid=app.project_document()['components'][0]['id']
    request(app,'assign',component=cid,footprint=None)
    report=pcb_export.preflight(app.project_document())
    assert 'R1' in report['unassigned'] and report['unmapped_pins']==1
    app.project.data['views']['pcb']['outline']=[]
    with pytest.raises(ValueError,match='outline'):pcb_export.build(app.project_document(),'review')


def test_new_copper_problem_blocks_fabrication(tmp_path):
    app=complete(tmp_path);cid=app.project_document()['components'][0]['id']
    request(app,'place',component=cid,at=[20,5])
    with pytest.raises(ValueError,match='copper-check'):pcb_export.build(app.project_document())


def test_exact_rounded_pad_data_and_clipping():
    pad=pcb.LIBRARY['R_0805_2012Metric']['pads'][0]
    assert pcb.LIBRARY['TQFP-48_7x7mm_P0.5mm']['silk_polygons']
    assert pad['shape']=='roundrect' and pad['radius']==pytest.approx(min(pad['width'],pad['height'])*.243902)
    assert pcb_export.clipped([-1,1],[2,1],50,40)==([.25,1.0],[2,1])
    assert pcb_export.clipped([-1,-1],[-2,-2],50,40) is None


def test_rotated_export_coordinates_and_empty_drill_file(tmp_path):
    app=setup(tmp_path);cid=app.project_document()['components'][0]['id']
    request(app,'place',component=cid,at=[10,15],rotation=90)
    raw,_,_=pcb_export.build(app.project_document(),'review');z=archive(raw)
    assert '10.0,25.0,270,top' in z.read('placement.csv').decode()
    assert z.read('PTH.drl').decode()=='M48\n;TYPE=PLATED\nMETRIC\n%\nG05\nM30\n'
    assert 'LPC' in z.read('F_SilkS.gto').decode()


def test_export_filename_cannot_escape_zip_or_save_dialog(tmp_path):
    app=complete(tmp_path);app.project.data['name']='../../secret/board\nname'
    raw,name,_=pcb_export.build(app.project_document())
    assert '/' not in name and '\\' not in name and '..' not in name
    assert all('/' not in p and '\\' not in p for p in archive(raw).namelist())


def test_export_http_download_and_invalid_mode(tmp_path):
    app=complete(tmp_path)
    async def scenario():
        webapp=make_app(None,workspace=app.workspace_file)
        async with TestClient(TestServer(webapp)) as client:
            response=await client.get('/api/pcb/export')
            assert response.status==200 and response.content_type=='application/zip'
            assert 'attachment' in response.headers['Content-Disposition']
            assert archive(await response.read()).testzip() is None
            bad=await client.get('/api/pcb/export?mode=other')
            assert bad.status==400
    asyncio.run(scenario())


def test_independent_cam_parser_preserves_layers_drills_and_rotation(tmp_path):
    gerbonara=pytest.importorskip('gerbonara',reason='install requirements-cam-test.txt for independent CAM validation')
    app=complete(tmp_path)
    cid=app.project_document()['components'][0]['id']
    request(app,'place',component=cid,at=[10,15],rotation=90)
    raw,_,_=pcb_export.build(app.project_document(),'review')
    z=archive(raw)
    for name in z.namelist():(tmp_path/name).write_bytes(z.read(name))
    parsed={name:gerbonara.GerberFile.open(tmp_path/name) for name in z.namelist() if name.endswith(('.gtl','.gbl','.gts','.gbs','.gtp','.gto','.gm1'))}
    assert parsed['B_Cu.gbl'].file_attrs['.FileFunction']==('Copper','L2','Bot','Signal')
    assert parsed['F_Mask.gts'].file_attrs['.FilePolarity']==('Negative',)
    assert parsed['B_Mask.gbs'].file_attrs['.FilePolarity']==('Negative',)
    assert parsed['Edge_Cuts.gm1'].bounding_box()==((-.025,-.025),(50.025,40.025))
    assert len(parsed['B_Cu.gbl'].objects)==3
    flashes=[obj for obj in parsed['F_Cu.gtl'].objects if type(obj).__name__=='Flash']
    assert any(obj.x==pytest.approx(10) and obj.y==pytest.approx(25.9125) for obj in flashes)
    drill=gerbonara.ExcellonFile.open(tmp_path/'PTH.drl')
    assert [(p.x,p.y,p.tool.diameter) for p in drill.objects]==[(19.0875,32.0,.3),(19.0875,20.0,.3)]


def test_mcu_pin_one_marker_survives_manufacturing_export(tmp_path):
    from tools.pp_web.server import App
    app=App('chip-avr64ea48-tqfp48',None,workspace=tmp_path/'chip.json')
    chip=app.project_document()['components'][0]
    request(app,'outline',width=50,height=40)
    request(app,'assign',component=chip['id'],footprint='TQFP-48_7x7mm_P0.5mm')
    raw,_,_=pcb_export.build(app.project_document(),'review')
    z=archive(raw)
    assert z.read('F_Cu.gtl').decode().count('D03*')==48
    assert 'G36*' in z.read('F_SilkS.gto').decode()
