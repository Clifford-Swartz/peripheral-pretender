"""Two-layer pad-to-pad routing and copper geometry checks (mm).

The geometry checks are the Rust EDA core's (tools/pp_eda, eda/crates/checks):
real pad shapes, both layers, vias and holes. Without the compiled module
(py scripts/build_eda.py) the conservative pure-Python checks below run
instead; they treat every pad as a box on the top layer.
"""
from copy import deepcopy
import math
from pathlib import Path
from uuid import uuid4

from .. import pp_eda

FOOTPRINTS=Path(__file__).with_name('footprints')

LAYERS=('F.Cu','B.Cu')
RULES={'clearance':0.2,'edge':0.25,'min_width':0.15}


def position(value):
    if not isinstance(value,list) or len(value)!=2 or any(isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) or abs(v)>1000 for v in value):
        raise ValueError('route coordinates must be finite millimetres within 1000')
    return list(value)


def pads(data,library,pin_map):
    pcb=data['views']['pcb']; result={}
    for c in data['components']:
        fp=library.get(pcb['assignments'].get(c['id']));at=pcb['placements'].get(c['id'])
        if not fp or not at:continue
        angle=pcb['rotations'].get(c['id'],0)*math.pi/180
        for p in fp['pads']:
            pid=pin_map(c).get(p['number'])
            if not pid:continue
            x=at[0]+p['x']*math.cos(angle)-p['y']*math.sin(angle)
            y=at[1]+p['x']*math.sin(angle)+p['y']*math.cos(angle)
            w,h=p['width'],p['height']
            if abs(round(angle*180/math.pi))%180==90:w,h=h,w
            net=next((n['id'] for n in data['nets'] if pid in n['pins']),None)
            result[pid]={'at':[x,y],'rect':[x-w/2,y-h/2,x+w/2,y+h/2],
                         'net':net or 'unconnected:'+pid,'component':c['id'],'ref':c['ref'],'number':p['number']}
    return result


def point_segment(p,a,b):
    dx,dy=b[0]-a[0],b[1]-a[1];length=dx*dx+dy*dy
    t=max(0,min(1,((p[0]-a[0])*dx+(p[1]-a[1])*dy)/length)) if length else 0
    return math.hypot(p[0]-a[0]-t*dx,p[1]-a[1]-t*dy)


def segments(a,b,c,d):
    def cross(p,q,r):return (q[0]-p[0])*(r[1]-p[1])-(q[1]-p[1])*(r[0]-p[0])
    if cross(a,b,c)*cross(a,b,d)<0 and cross(c,d,a)*cross(c,d,b)<0:return 0
    return min(point_segment(a,c,d),point_segment(b,c,d),point_segment(c,a,b),point_segment(d,a,b))


def segment_rect(a,b,r):
    if any(r[0]<=p[0]<=r[2] and r[1]<=p[1]<=r[3] for p in (a,b)):return 0
    corners=[[r[0],r[1]],[r[2],r[1]],[r[2],r[3]],[r[0],r[3]]]
    return min(segments(a,b,p,corners[(i+1)%4]) for i,p in enumerate(corners))


def rect_distance(a,b):
    return math.hypot(max(a[0]-b[2],b[0]-a[2],0),max(a[1]-b[3],b[1]-a[3],0))


def resolved(route,pad_map):
    route=deepcopy(route)
    if route['a'] not in pad_map or route['b'] not in pad_map:raise ValueError('route endpoint has no assigned pad')
    route['points'][0]=pad_map[route['a']]['at'];route['points'][-1]=pad_map[route['b']]['at']
    return route


def inspect(data,library,pin_map):
    pcb=data['views']['pcb'];pad_map=pads(data,library,pin_map)
    violations=[];routes=[];copper=[];connections=[]
    def issue(kind,items,at,message):
        violations.append({'kind':kind,'items':items,'at':at,'message':message})
    for raw in pcb.get('routes',[]):
        try:
            route=resolved(raw,pad_map)
            if pad_map[route['a']]['net']!=route['net'] or pad_map[route['b']]['net']!=route['net']:
                raise ValueError('circuit net changed; remove and redraw this route')
            connections.append([route['a'],route['b']])
            route['valid']=True
        except ValueError as e:
            route=deepcopy(raw);route['valid']=False
            issue('stale-route',[route['id']],route['points'][0],str(e))
        routes.append(route)
        for i,(a,b) in enumerate(zip(route['points'],route['points'][1:])):
            copper.append({'id':route['id'],'net':route['net'],'a':a,'b':b,'radius':route['width']/2,'layers':[route['layers'][i]]})
        for i in range(1,len(route['points'])-1):
            if route['layers'][i-1]!=route['layers'][i]:
                p=route['points'][i]
                copper.append({'id':route['id'],'net':route['net'],'a':p,'b':p,'radius':route['via_diameter']/2,'layers':list(LAYERS)})
    if pp_eda.available():
        try:
            _core_checks(data,pin_map,routes,issue)
        except pp_eda.EdaError as e:
            # Say so, and still check: a board view with no checks at all
            # is worse than one checked the old way.
            issue('check-error',[],[0,0],f'The EDA core could not check this board ({e}); the built-in checks ran instead.')
            _python_checks(pcb,pad_map,copper,issue)
    else:
        _python_checks(pcb,pad_map,copper,issue)
    # Collapse repeat segment/via reports for the same pair and issue kind.
    unique={}
    for v in violations:unique.setdefault((v['kind'],tuple(sorted(v['items']))),v)
    return {'routes':routes,'violations':list(unique.values()),'connections':connections,'rules':RULES}


def core_document(data,pin_map,routes):
    """The project graph as the core reads it: this view's pin-to-pad map
    and the given routes, their ends already where this module put them."""
    pcb=data['views']['pcb']
    doc={k:data[k] for k in ('schema_version','id','name','components','nets') if k in data}
    doc['pcb_pin_maps']={c['id']:pin_map(c) for c in data['components'] if pcb['assignments'].get(c['id'])}
    # Ends are resolved here (a stale route keeps its drawn ends), so the
    # core must not anchor them again: it gets no endpoint pins.
    doc['views']={'pcb':dict(pcb,routes=[dict(r,a='',b='') for r in routes])}
    return doc


def core_profile():
    """This view's three rules as a rule profile for the core's DRC"""
    return {'schema':1,'id':'pp-web-view','name':'PCB view rules','fab':'','units':'mm',
            'rules':{'min_clearance':RULES['clearance'],'min_copper_to_edge':RULES['edge'],'min_track_width':RULES['min_width']}}


def _core_checks(data,pin_map,routes,issue):
    read=pp_eda.from_project(core_document(data,pin_map,routes),FOOTPRINTS)
    report=pp_eda.check(read['design'],core_profile(),copper_only=True)
    ids=read['map']
    def ident(item):
        if item['type']=='pad':
            return ids['pads'].get(f"{item['reference']}.{item['number']}",f"{item['reference']}.{item['number']}")
        return ids['tracks' if item['type']=='track' else 'vias'][item['index']]
    for v in report['violations']:
        rule=v['rule']
        if rule in ('no-outline','board-size'):continue
        items=[i for i in v['items'] if i['type'] in ('pad','track','via')]
        pads=[f"{i['reference']}.{i['number']}" for i in items if i['type']=='pad']
        at=[v['at'][0]/1e6,v['at'][1]/1e6]
        if rule in ('short','clearance','hole-clearance'):
            kind='short' if rule=='short' else 'clearance'
            if len(pads)==2:message=f"Pads {pads[0]} and {pads[1]} violate {RULES['clearance']} mm clearance"
            elif pads:message=f"Copper near {pads[0]} violates {RULES['clearance']} mm clearance"
            else:message='Copper on different nets intersects or violates clearance'
        elif rule in ('edge-clearance','outside-board'):
            kind='edge'
            message=f"Pad {pads[0]} is too close to the board edge" if pads else 'Track or via is too close to the board edge'
        else:
            kind,message=rule,v['message']
        issue(kind,[ident(i) for i in items],at,message)


def _python_checks(pcb,pad_map,copper,issue):
    pad_items=list(pad_map.items())
    for i,(aid,a) in enumerate(pad_items):
        for bid,b in pad_items[i+1:]:
            if a['net']==b['net']:continue
            gap=rect_distance(a['rect'],b['rect'])
            if gap<RULES['clearance']-1e-8:
                issue('short' if gap<=1e-8 else 'clearance',[aid,bid],a['at'],f"Pads {a['ref']}.{a['number']} and {b['ref']}.{b['number']} violate {RULES['clearance']} mm clearance")
    for i,item in enumerate(copper):
        for pid,pad in pad_items:
            if item['net']==pad['net']:continue
            gap=segment_rect(item['a'],item['b'],pad['rect'])-item['radius']
            if gap<RULES['clearance']-1e-8 and 'F.Cu' in item['layers']:
                issue('short' if gap<=0 else 'clearance',[item['id'],pid],pad['at'],f"Copper near {pad['ref']}.{pad['number']} violates {RULES['clearance']} mm clearance")
        for other in copper[i+1:]:
            if item['id']==other['id'] or item['net']==other['net'] or not set(item['layers'])&set(other['layers']):continue
            gap=segments(item['a'],item['b'],other['a'],other['b'])-item['radius']-other['radius']
            if gap<RULES['clearance']-1e-8:
                issue('short' if gap<=0 else 'clearance',[item['id'],other['id']],item['a'],'Copper on different nets intersects or violates clearance')
    outline=pcb.get('outline',[])
    if len(outline)==4:
        w,h=outline[1][0],outline[2][1]
        for pid,pad in pad_items:
            r=pad['rect']
            if min(r[0],r[1],w-r[2],h-r[3])<RULES['edge']-1e-8:
                issue('edge',[pid],pad['at'],f"Pad {pad['ref']}.{pad['number']} is too close to the board edge")
        for item in copper:
            if min(min(p[0],p[1],w-p[0],h-p[1]) for p in (item['a'],item['b']))-item['radius']<RULES['edge']-1e-8:
                issue('edge',[item['id']],item['a'],'Track or via is too close to the board edge')


def add(data,request,library,pin_map):
    pcb=data['views']['pcb']
    if len(pcb.get('outline',[]))!=4:raise ValueError('apply board dimensions before routing')
    pad_map=pads(data,library,pin_map);a,b=request.get('a'),request.get('b')
    if not isinstance(a,str) or not isinstance(b,str) or a==b or a not in pad_map or b not in pad_map:
        raise ValueError('choose two different assigned pads')
    net=pad_map[a]['net']
    if net.startswith('unconnected:') or net!=pad_map[b]['net']:raise ValueError('pads must belong to the same circuit net')
    points=request.get('points');layers=request.get('layers');width=request.get('width',.25)
    if not isinstance(points,list) or not 2<=len(points)<=200:raise ValueError('route must have 2 to 200 points')
    points=[position(p) for p in points]
    if not isinstance(layers,list) or len(layers)!=len(points)-1 or any(l not in LAYERS for l in layers):raise ValueError('choose a copper layer for each segment')
    if layers[0]!='F.Cu' or layers[-1]!='F.Cu':raise ValueError('top-side SMD pads must start and finish on F.Cu; use vias to return')
    if isinstance(width,bool) or not isinstance(width,(int,float)) or not math.isfinite(width) or not RULES['min_width']<=width<=3:
        raise ValueError('track width must be between 0.15 and 3 mm')
    points[0]=pad_map[a]['at'];points[-1]=pad_map[b]['at']
    if any(math.dist(p,q)<1e-6 for p,q in zip(points,points[1:])):raise ValueError('route contains a zero-length segment')
    route={'id':str(uuid4()),'a':a,'b':b,'net':net,'points':points,'layers':layers,
           'width':width,'via_diameter':.6,'via_drill':.3}
    candidate=deepcopy(data);candidate['views']['pcb']['routes'].append(route)
    problems=[v for v in inspect(candidate,library,pin_map)['violations'] if route['id'] in v['items']]
    if problems:raise ValueError(problems[0]['message'])
    return route
