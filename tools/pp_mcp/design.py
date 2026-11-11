"""Bounded MCP tools for the shared Circuit/PCB project. All edits use the web API."""
from typing import Any,Literal
import math
import anyio
try:
    from mcp.server.mcpserver.exceptions import ToolError
except ImportError:
    from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations
from .bench import BENCH,BenchError
from ..pp_web.bench import PARTS,LED_VF,CLICK_IDS


async def _call(fn,*args):
    try:return await anyio.to_thread.run_sync(fn,*args)
    except (BenchError,OSError,ValueError) as error:raise ToolError(str(error)) from error


async def _document():
    data=await _call(BENCH.call,'GET','/api/project')
    if data.get('design_api',0)<1:raise ToolError('Restart the updated extension/engine to enable design tools.')
    return data


def _page(items,offset,limit):
    if isinstance(offset,bool) or offset<0:raise ToolError('offset must be nonnegative')
    if isinstance(limit,bool) or not 1<=limit<=100:raise ToolError('limit must be between 1 and 100')
    return {'items':items[offset:offset+limit],'total':len(items),
            'next_offset':offset+limit if offset+limit<len(items) else None}


def _component(data,reference):
    exact=next((c for c in data['components'] if c['id']==reference),None)
    if exact:return exact
    matches=[c for c in data['components'] if reference in (c['ref'],c['source'])]
    if len(matches)!=1:raise ToolError('Unknown or ambiguous component; use a UUID from project_status.')
    return matches[0]


def _pin(data,reference):
    for port in data['power_ports']:
        if reference in (port['id'],port['name'],'rail:'+port['name']):return port['id']
    matches=[]
    for c in data['components']:
        for pin in c['pins']:
            if pin['id']==reference:return pin['id']
            if reference in (c['ref']+'.'+pin['number'],c['ref']+'.'+pin['name']):matches.append(pin['id'])
    if len(set(matches))!=1:raise ToolError('Unknown or ambiguous pin; inspect project_component and use a pin UUID or unique ref.pin.')
    return matches[0]


def _pad(data,pin):
    for c in data['components']:
        number=next((number for number,pid in data['pcb_pin_maps'][c['id']].items() if pid==pin),None)
        fid=data['views']['pcb']['assignments'].get(c['id']);fp=data['pcb_library'].get(fid)
        at=data['views']['pcb']['placements'].get(c['id'])
        if number is None or not fp or at is None:continue
        pad=next(p for p in fp['pads'] if p['number']==number)
        angle=data['views']['pcb']['rotations'].get(c['id'],0)*math.pi/180
        return [at[0]+pad['x']*math.cos(angle)-pad['y']*math.sin(angle),at[1]+pad['x']*math.sin(angle)+pad['y']*math.cos(angle)]
    raise ToolError('Pin has no assigned physical pad; use pcb_footprints and pcb_assign_footprint.')


def _summary(data):
    checks=data.get('pcb_routing',{})
    return {'project_id':data['id'],'name':data['name'],'engine':BENCH.url,
            'selected':data['ui']['selected'],'view':data['ui']['view'],
            'component_count':len(data['components']),'net_count':len(data['nets']),
            'connection_count':len(data['connections']),
            'pcb':{'footprints':len(data['views']['pcb']['assignments']),
                   'outline_mm':data['views']['pcb']['outline'],
                   'routes':len(data['views']['pcb']['routes']),
                   'copper_issues':len(checks.get('violations',[]))}}


async def _edit(request):
    await _call(BENCH.request,request)
    return await _document()


async def project_status(offset:int=0,limit:int=50)->dict[str,Any]:
    """Start here: identify the live project and engine; list components with stable UUIDs and pin counts. Paginated; no full geometry dump. Use PP_BENCH_URL to explicitly target an engine, or the VS Code workspace discovery. Every item Simulation shows is a component: boards (source twin:b1), a Click on a board's socket (slot:b1/ext1, with 'host': its board and socket) and bench parts (part:R1). 'pcb' is what PCB can do with it: placed, unassigned, no-footprint, or prototype (a dev board or Click: no footprint, a PCB starts from the chip). 'design' is set for a product design (chip plus data-sheet support circuit)."""
    data=await _document()
    refs={c['id']:c['ref'] for c in data['components']}
    components=[{'id':c['id'],'ref':c['ref'],'name':c['name'],'kind':c['kind'],'source':c['source'],
                 'pin_count':len(c['pins']),'footprint':c['footprint'],
                 'pcb':data.get('pcb_states',{}).get(c['id'],{}).get('state'),
                 **({'host':{'board':refs.get(c['host']['component']),'socket':c['host']['header']}} if c.get('host') else {})}
                for c in data['components']]
    design=data.get('design')
    return {**_summary(data),'components':_page(components,offset,limit),
            **({'design':{k:design[k] for k in ('kind','device','package','record') if k in design}|
                {'pending':[{k:x[k] for k in ('ref','type','role','why')} for x in design.get('pending',[])]}} if design else {}),
            'power_ports':data['power_ports'],'units':{'circuit':'canvas coordinates','pcb':'millimetres'}}


async def project_component(component:str,pin_query:str='',offset:int=0,limit:int=50)->dict[str,Any]:
    """Inspect one component by UUID, ref (R1/b2) or source (part:R1). Return pin UUIDs, net membership, pad positions, properties, placements and matching footprints. Search pins by name/number; duplicate pin names require UUID/number."""
    data=await _document();c=_component(data,component);pins=[]
    for p in c['pins']:
        if pin_query.lower() not in (p['number']+' '+p['name']).lower():continue
        net=next((n for n in data['nets'] if p['id'] in n['pins']),None)
        try:at=_pad(data,p['id'])
        except ToolError:at=None
        pins.append({'id':p['id'],'number':p['number'],'name':p['name'],'connectable':p['connectable'],
                     'net_id':net['id'] if net else None,'net':net['name'] if net else None,'pad_mm':at})
    return {'project_id':data['id'],**{k:c[k] for k in ('id','ref','name','source','kind','package','footprint','properties')},
            'pins':_page(pins,offset,limit),'footprint_options':data['pcb_options'][c['id']],
            'circuit_at':data['views']['circuit']['placements'].get(c['id']),
            'pcb_at_mm':data['views']['pcb']['placements'].get(c['id']),
            'pcb_rotation':data['views']['pcb']['rotations'].get(c['id'],0)}


async def project_net(net:str|None=None,offset:int=0,limit:int=50)->dict[str,Any]:
    """List circuit nets, or inspect a net by UUID/exact name with paginated members, rails and explicit wire IDs. Pass a wire UUID (kind 'wire') to circuit_disconnect; kind 'plug' is a Click's socket contact, removed only by taking the Click off its socket (bench_plug with click null). Crossing coordinates never imply a circuit junction."""
    data=await _document()
    if net is None:return {'project_id':data['id'],'nets':_page([{'id':n['id'],'name':n['name'],'pin_count':len(n['pins']),'rails':n['rails']} for n in data['nets']],offset,limit)}
    matches=[n for n in data['nets'] if net in (n['id'],n['name'])]
    if len(matches)!=1:raise ToolError('Unknown or ambiguous net; use a net UUID.')
    n=matches[0];members=[{'component':c['id'],'ref':c['ref'],'pin':p['id'],'number':p['number'],'name':p['name']}
                         for c in data['components'] for p in c['pins'] if p['id'] in n['pins']]
    ids=set(n['pins'])|{p['id'] for p in data['power_ports'] if p['name'] in n['rails']}
    wires=[w for w in data['connections'] if w['a'] in ids and w['b'] in ids]
    return {'id':n['id'],'name':n['name'],'rails':n['rails'],'members':_page(members,offset,limit),'wires':_page(wires,offset,limit)}


async def circuit_catalog()->dict[str,Any]:
    """Available circuit part types, terminals and editable property defaults. Use pcb_footprints for matching PCB packages. Board/chip targets are added using bench_add_board. No universal chip/footprint support is implied."""
    await _document()
    return {'parts':[{'type':key,**spec} for key,spec in PARTS.items()],
            'led_colors':sorted(LED_VF),'click_ids':sorted(CLICK_IDS),
            'property_rules':'Numeric values must be finite; positive except vth >= 0 and pot position 0..1. ohms/ron/rpm_per_volt >= 0.001; farads/henries >= 1e-15.'}


async def model_coverage(device:str|None=None,board:str|None=None)->dict[str,Any]:
    """Read model coverage, assumptions and scoped evidence from the active engine.
    Exact device or board IDs only. Coverage is not a validation pass; missing
    features remain unsupported and board evidence never inherits from siblings.
    """
    from urllib.parse import urlencode
    query=urlencode({k:v for k,v in {'device':device,'board':board}.items() if v is not None})
    return await _call(BENCH.call,'GET','/api/models'+('?' + query if query else ''))


async def circuit_add_part(part_type:str,ref:str,properties:dict[str,Any]|None=None)->dict[str,Any]:
    """Add one part without replacing other parts or wiring. ref is unique, 1..64 letters/digits/_/-, starting with letter/_. Properties must match circuit_catalog. Returns its stable UUID; use circuit_move for schematic placement."""
    await _document();data=await _edit({'type':'circuit-part','action':'add','part_type':part_type,'ref':ref,'properties':properties or {}})
    c=_component(data,'part:'+ref)
    return {**_summary(data),'component':{'id':c['id'],'ref':c['ref'],'pins':[{k:p[k] for k in ('id','number','name')} for p in c['pins']]}}


async def circuit_update_part(component:str,properties:dict[str,Any])->dict[str,Any]:
    """Update editable properties of one circuit part through the validated backend. Boards/MCUs use existing bench tools. Property/part changes clear wire undo history, as in the UI."""
    data=await _document();c=_component(data,component)
    after=await _edit({'type':'circuit-part','action':'update','component':c['id'],'properties':properties})
    return {**_summary(after),'component':c['id'],'properties':_component(after,c['id'])['properties']}


async def circuit_remove_part(component:str)->dict[str,Any]:
    """Remove one circuit part and its attached logical wires. Other components stay. PCB routes referencing deleted pins become stale for review. Use bench_remove_board for boards/MCUs."""
    data=await _document();c=_component(data,component)
    return _summary(await _edit({'type':'circuit-part','action':'remove','component':c['id']}))


async def circuit_connect(a:str,b:str)->dict[str,Any]:
    """Connect two pin UUIDs or unique ref.pin labels (R1.a, b2.7). Power ports accept rail:GND, rail:3V3, rail:5V. Uses the live circuit/solver; it can change firmware behavior. Returns matching explicit wire IDs."""
    data=await _document();a,b=_pin(data,a),_pin(data,b)
    after=await _edit({'type':'circuit-edit','action':'connect','a':a,'b':b})
    return {**_summary(after),'connections':[w for w in after['connections'] if {w['a'],w['b']}=={a,b}][:10],
            'note':'Already-connected aliases need no extra wire; inspect project_net if connections is empty.'}


async def circuit_disconnect(connection:str)->dict[str,Any]:
    """Remove one explicit wire by its connection UUID from project_net/circuit_connect; does not disconnect every member of a net. A socket contact (kind 'plug') is not a wire and is refused."""
    await _document()
    return _summary(await _edit({'type':'circuit-edit','action':'disconnect','connection':connection}))


async def circuit_move(component:str,x:float,y:float)->dict[str,Any]:
    """Move/select one schematic symbol in Circuit canvas coordinates, not PCB millimetres. Wires stay attached. PCB/Simulation placements are unchanged; the user's editor switches to Circuit."""
    data=await _document();c=_component(data,component)
    after=await _edit({'type':'project-view','view':'circuit','selected':c['id'],'at':[x,y]})
    return {**_summary(after),'component':c['id'],'circuit_at':after['views']['circuit']['placements'][c['id']]}


async def circuit_history(action:Literal['undo','redo'])->dict[str,Any]:
    """Undo/redo a circuit WIRE edit only, using the shared UI history. This does not undo PCB placement, tracks or component/property changes."""
    await _document()
    return _summary(await _edit({'type':'circuit-edit','action':action}))


async def pcb_footprints(component:str|None=None,footprint:str|None=None,offset:int=0,limit:int=50)->dict[str,Any]:
    """List bundled footprints, matching options for a component, or paginated pad geometry for one footprint. Pad numbers map through project_component; LED pad 1=cathode, 2=anode. Empty options means unsupported, not guessed geometry."""
    data=await _document();library=data['pcb_library']
    if footprint is not None:
        if footprint not in library:raise ToolError('Unknown bundled footprint')
        fp=library[footprint]
        return {'id':footprint,'source':fp['source'],'pads':_page(fp['pads'],offset,limit)}
    ids=data['pcb_options'][_component(data,component)['id']] if component else list(library)
    return {'footprints':_page([{'id':fid,'pad_count':len(library[fid]['pads']),'source':library[fid]['source']} for fid in ids],offset,limit)}


async def pcb_assign_footprint(component:str,footprint:str|None)->dict[str,Any]:
    """Assign an explicitly matching bundled footprint; null unassigns it. Existing route endpoints without pads become stale. Returns pad mappings/positions via project_component."""
    data=await _document();c=_component(data,component)
    after=await _edit({'type':'pcb-edit','action':'assign','component':c['id'],'footprint':footprint})
    return {**_summary(after),'component':c['id'],'footprint':_component(after,c['id'])['footprint']}


async def pcb_outline(width_mm:float,height_mm:float)->dict[str,Any]:
    """Set a rectangular PCB outline, 10..500 mm per side. Existing pads/copper are checked against the changed board edge."""
    await _document()
    return _summary(await _edit({'type':'pcb-edit','action':'outline','width':width_mm,'height':height_mm}))


async def pcb_place(component:str,x_mm:float,y_mm:float,rotation:Literal[0,90,180,270]|None=None)->dict[str,Any]:
    """Place an assigned footprint in PCB millimetres; optional rotation is clockwise in the editor. Route endpoints follow, intermediate bends stay fixed; inspect pcb_checks after changes."""
    data=await _document();c=_component(data,component)
    req={'type':'pcb-edit','action':'place','component':c['id'],'at':[x_mm,y_mm]}
    if rotation is not None:req['rotation']=rotation
    after=await _edit(req)
    return {**_summary(after),'component':c['id'],'at_mm':after['views']['pcb']['placements'][c['id']],
            'rotation':after['views']['pcb']['rotations'][c['id']]}


async def pcb_route(a:str,b:str,waypoints:list[list[float]]|None=None,layers:list[Literal['F.Cu','B.Cu']]|None=None,width_mm:float=.25)->dict[str,Any]:
    """Draw a manual pad-to-pad route on one circuit net. a/b are pin UUIDs or unique ref.pin labels. Waypoints exclude endpoint centers, which are resolved automatically in mm. layers has len(waypoints)+1 entries (default all F.Cu). Changing adjacent segment layers creates a 0.6/0.3 mm via at their shared waypoint. Bundled SMD pads must start/end on F.Cu. Backend rejects shorts/clearance violations; no autorouting or mid-track branching."""
    data=await _document();a,b=_pin(data,a),_pin(data,b);points=[_pad(data,a),*(waypoints or []),_pad(data,b)]
    before={r['id'] for r in data['views']['pcb']['routes']}
    after=await _edit({'type':'pcb-edit','action':'route','a':a,'b':b,'points':points,
                       'layers':layers if layers is not None else ['F.Cu']*(len(points)-1),'width':width_mm})
    added=[r for r in after['pcb_routing']['routes'] if r['id'] not in before and r['a']==a and r['b']==b]
    return {**_summary(after),'routes_added':added[:5]}


async def pcb_routes(offset:int=0,limit:int=50)->dict[str,Any]:
    """Read saved routes with resolved endpoint positions, layer per segment, width, fixed via dimensions and stale-net status. Paginated. Use the route UUID to remove an entire route."""
    data=await _document()
    return {'project_id':data['id'],'units':'mm','routes':_page(data['pcb_routing']['routes'],offset,limit)}


async def pcb_remove_route(route:str)->dict[str,Any]:
    """Remove one entire pad-to-pad route and its vias using its UUID. Logical circuit connections stay unchanged; airwires return."""
    await _document()
    return _summary(await _edit({'type':'pcb-edit','action':'delete-route','route':route}))


async def pcb_checks(offset:int=0,limit:int=50)->dict[str,Any]:
    """Read copper issues and manufacturing preflight: missing footprints/pads, unrouted endpoint groups, stale routes, copper shorts/clearances and board edges. A ready result covers implemented checks only, not full electrical/fabricator validation. Issues are paginated; coordinates are mm."""
    data=await _document();report=await _call(BENCH.call,'GET','/api/pcb/export-report')
    return {'project_id':data['id'],'ready':report['ready'],'blockers':report['blockers'][:30],
            'warnings':report['warnings'][:20],'unassigned':_page(report['unassigned'],offset,limit),
            'unrouted':report['unrouted'],'unmapped_pins':report['unmapped_pins'],'rules':report['rules'],
            'issues':_page(report['copper_issues'],offset,limit)}


async def pcb_export(output_path:str,mode:Literal['review','fabrication']='review',overwrite:bool=False)->dict[str,Any]:
    """Save a manufacturing ZIP to an absolute local .zip path; parent directory must exist. Defaults to clearly marked review mode. Fabrication mode refuses incomplete/check-failing designs. Never overwrites unless overwrite=true; atomically saves, returns file SHA256 and compact report. No upload, ordering, UI save dialog or ZIP bytes in the conversation."""
    await _document()
    return await _call(BENCH.export,output_path,mode,overwrite)


TOOLS=[model_coverage,project_status,project_component,project_net,circuit_catalog,circuit_add_part,circuit_update_part,
       circuit_remove_part,circuit_connect,circuit_disconnect,circuit_move,circuit_history,
       pcb_footprints,pcb_assign_footprint,pcb_outline,pcb_place,pcb_route,pcb_routes,pcb_remove_route,pcb_checks,pcb_export]
READ_ONLY={'model_coverage','project_status','project_component','project_net','circuit_catalog','pcb_footprints','pcb_routes','pcb_checks'}


def register(mcp):
    for tool in TOOLS:
        mcp.tool(annotations=ToolAnnotations(readOnlyHint=tool.__name__ in READ_ONLY,
                 destructiveHint=tool.__name__ in {'circuit_remove_part','circuit_disconnect','pcb_remove_route','pcb_export'},
                 openWorldHint=False))(tool)
