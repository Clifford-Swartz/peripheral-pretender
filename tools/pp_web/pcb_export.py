"""Generate two-layer CAM files and a preflight report without changing the project.

The Gerber and drill files come from the Rust EDA core (tools/pp_eda,
eda/crates/fab), which reads each file back and compares it with the board
before returning it. Without the compiled module (py scripts/build_eda.py)
the pure-Python writer below is used instead.
"""
from copy import deepcopy
from datetime import datetime,timezone
import csv
import hashlib
import io
import json
import math
import re
import zipfile

from . import pcb,pcb_routing
from .. import pp_eda
from ._vendor.gerber_writer import DataLayer,Circle,Rectangle,RoundedRectangle,Path as GerberPath,set_generation_software

VERSION='0.13.0'
MASK_EXPANSION=.05
SILK_CLEARANCE=.10
set_generation_software('Peripheral Pretender','PCB export',VERSION)


def preflight(data):
    if data['views']['pcb'].get('native'):
        from . import pcb_native
        return pcb_native.report(data)
    layout=data['views']['pcb'];checks=pcb_routing.inspect(data,pcb.LIBRARY,pcb.pin_map)
    blockers=[];warnings=[]
    outline=layout.get('outline',[])
    valid_outline=(len(outline)==4 and outline[0]==[0,0] and outline[1][1]==0 and outline[3][0]==0
                   and outline[2]==[outline[1][0],outline[3][1]]
                   and all(isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v) for p in outline for v in p)
                   and 10<=outline[1][0]<=500 and 10<=outline[3][1]<=500)
    if not valid_outline:blockers.append('Apply a rectangular board outline between 10 and 500 mm.')
    missing=[c['ref'] for c in data['components'] if not layout['assignments'].get(c['id'])]
    invalid=[c['ref'] for c in data['components'] if layout['assignments'].get(c['id']) and layout['assignments'][c['id']] not in pcb.options(c)]
    if invalid:blockers.append('Unsupported footprint assignments: '+', '.join(invalid)+'.')
    if missing:blockers.append('Assign footprints to: '+', '.join(missing)+'.')
    if not layout['assignments']:blockers.append('Assign at least one footprint.')
    pad_map=pcb_routing.pads(data,pcb.LIBRARY,pcb.pin_map)
    parents={}
    def find(p):
        parents.setdefault(p,p)
        if parents[p]!=p:parents[p]=find(parents[p])
        return parents[p]
    for a,b in checks['connections']:parents[find(a)]=find(b)
    unrouted=0;unmapped=0
    for net in data['nets']:
        pins=[p for p in net['pins'] if p in pad_map]
        unmapped+=len(net['pins'])-len(pins)
        unrouted+=max(0,len({find(p) for p in pins})-1)
    if unrouted:blockers.append(f'Finish {unrouted} unrouted connection(s).')
    if unmapped:blockers.append(f'{unmapped} circuit net pin(s) have no physical pad.')
    if checks['violations']:blockers.append(f"Resolve {len(checks['violations'])} copper-check issue(s).")
    power=[n['name'] for n in data['nets'] if n['rails']]
    if power:warnings.append('Ideal supply rails do not create power connectors: '+', '.join(power)+'. Verify the physical power entry.')
    warnings.extend(['These checks do not validate electrical design, component selection, courtyard, mask webs or fabrication-specific rules.',
                     'Solder mask expansion is 0.05 mm. Vias have no dedicated mask openings; paste follows the footprint layer definitions and explicit stencil apertures. Review stencil thickness and aperture choices with the assembler.',
                     'Board thickness, material, copper weight and finish are unspecified; choose them with your fabricator.'])
    return {'ready':not blockers,'outline_valid':valid_outline,'blockers':blockers,'warnings':warnings,
            'unassigned':missing,'unrouted':unrouted,'unmapped_pins':unmapped,
            'copper_issues':checks['violations'],'rules':checks['rules'],'checks':checks}


def transform(p,at,angle):
    a=angle*math.pi/180
    return [at[0]+p[0]*math.cos(a)-p[1]*math.sin(a),at[1]+p[0]*math.sin(a)+p[1]*math.cos(a)]


_SEGMENTS={
 'a':((0,1),(.6,1)),'b':((.6,1),(.6,.5)),'c':((.6,.5),(.6,0)),
 'd':((0,0),(.6,0)),'e':((0,.5),(0,0)),'f':((0,1),(0,.5)),'g':((0,.5),(.6,.5)),
 'h':((0,1),(.3,.5)),'i':((.6,1),(.3,.5)),'j':((.3,.5),(0,0)),
 'k':((.3,.5),(.6,0)),'l':((.3,1),(.3,.5)),'m':((.3,.5),(.3,0))}
_GLYPHS=dict(zip('0123456789',['abcdef','bc','abged','abgcd','fgbc','afgcd','afgecd','abc','abcdefg','abfgcd']))
_GLYPHS.update(dict(zip('ABCDEFGHIJKLMNOPQRSTUVWXYZ',['abcefg','abcdefg','afed','abcdelm','afged','afge','afedcg','fbgec','adlm','bcde','feik','fed','febchi','febchk','abcdef','abfge','abcdefk','abfgek','afgcd','alm','fbcde','feij','febcjk','hijk','him','aijd'])))
_GLYPHS.update({'-':'g','_':'d','.':'m'})


def text_lines(text,reference):
    text=text.upper();width=max(0,len(text)*.9-.3)
    for index,char in enumerate(text):
        for segment in _GLYPHS.get(char,'abcdef'):
            a,b=_SEGMENTS[segment]
            yield ([reference[0]-width/2+index*.9+a[0],reference[1]-a[1]],
                   [reference[0]-width/2+index*.9+b[0],reference[1]-b[1]])


def clipped(a,b,width,height):
    dx,dy=b[0]-a[0],b[1]-a[1];low,high=0,1
    for p,q in [(-dx,a[0]-.25),(dx,width-.25-a[0]),(-dy,a[1]-.25),(dy,height-.25-a[1])]:
        if abs(p)<1e-12:
            if q<0:return None
            continue
        r=q/p
        if p<0:low=max(low,r)
        else:high=min(high,r)
        if low>high:return None
    return ([a[0]+low*dx,a[1]+low*dy],[a[0]+high*dx,a[1]+high*dy])


def clip_polygon(points,width,height):
    for axis,bound,positive in [(0,.25,True),(0,width-.25,False),(1,.25,True),(1,height-.25,False)]:
        source=points;points=[]
        if not source:break
        a=source[-1]
        for b in source:
            ain=a[axis]>=bound if positive else a[axis]<=bound
            bin=b[axis]>=bound if positive else b[axis]<=bound
            if ain!=bin:
                t=(bound-a[axis])/(b[axis]-a[axis]);points.append([a[0]+t*(b[0]-a[0]),a[1]+t*(b[1]-a[1])])
            if bin:points.append(b)
            a=b
    return points


def drill_file(vias,height):
    tools=sorted({v['drill'] for v in vias})
    lines=['M48',';TYPE=PLATED','METRIC']
    lines += [f'T{i+1:02d}C{diameter:.6f}' for i,diameter in enumerate(tools)]
    lines += ['%','G05']
    for i,diameter in enumerate(tools):
        lines.append(f'T{i+1:02d}')
        for via in vias:
            if via['drill']==diameter:lines.append(f"X{via['at'][0]:.6f}Y{height-via['at'][1]:.6f}")
    return '\n'.join(lines+['M30',''])


def gerber_text(layer):
    # Emit native X2 attributes rather than the writer's legacy comment encoding.
    text=layer.dumps_gerber()
    timestamp=datetime.now(timezone.utc).isoformat()
    text=re.sub(r'^G04 #@! TF.CreationDate,[^*]+\*$',f'G04 #@! TF.CreationDate,{timestamp}*',text,flags=re.M)
    text=re.sub(r'^G04 #@! ((?:TF|TA)\.[^*]+\*|TD\*)$',lambda match:'%'+match[1]+'%',text,flags=re.M)
    return text.replace('%MOMM*%','%TF.Part,Single*%\n%MOMM*%')


CORE_FILES={'F_Cu':'F_Cu.gtl','B_Cu':'B_Cu.gbl','F_Mask':'F_Mask.gts','B_Mask':'B_Mask.gbs',
            'F_Paste':'F_Paste.gtp','F_SilkS':'F_SilkS.gto','Edge_Cuts':'Edge_Cuts.gm1','PTH':'PTH.drl'}


def _core_cam(data,report):
    """Gerber and drill files by the Rust core, read back against the board"""
    document=pcb_routing.core_document(data,pcb.pin_map,report['checks']['routes'])
    read=pp_eda.from_project(document,pcb.ROOT)
    made=pp_eda.gerbers(read['design'],{'mask_expansion':MASK_EXPANSION,'silk_clearance':SILK_CLEARANCE,
                                         'creation_date':datetime.now(timezone.utc).isoformat()})
    return {name:made[key] for key,name in CORE_FILES.items()},len(read['design']['board']['vias'])


def _python_cam(data,report,layout,width,height):
    """Gerber and drill files by the vendored gerber_writer: the fallback"""
    xy=lambda p:(float(p[0]),float(height-p[1]))
    layers={
      'F_Cu.gtl':DataLayer('Copper,L1,Top,Signal'),
      'B_Cu.gbl':DataLayer('Copper,L2,Bot,Signal'),
      'F_Mask.gts':DataLayer('Soldermask,Top',negative=True),
      'B_Mask.gbs':DataLayer('Soldermask,Bot',negative=True),
      'F_Paste.gtp':DataLayer('Paste,Top'),
      'F_SilkS.gto':DataLayer('Legend,Top'),
      'Edge_Cuts.gm1':DataLayer('Profile,NP'),
    }
    def silk(a,b):
        segment=clipped(a,b,width,height)
        if segment and segment[0]!=segment[1]:layers['F_SilkS.gto'].add_trace_line(xy(segment[0]),xy(segment[1]),.12,'Legend')
    pads=[]
    for c in data['components']:
        fid=layout['assignments'].get(c['id']);fp=pcb.LIBRARY.get(fid);at=layout['placements'].get(c['id'])
        if not fp or not at:continue
        rotation=layout['rotations'].get(c['id'],0)
        for pad in fp['pads']:
            if pad['shape'] not in ('rect','roundrect'):raise ValueError('unsupported pad shape')
            center=transform([pad['x'],pad['y']],at,rotation)
            pads.append({'pad':pad,'at':center,'angle':-rotation})
            for name,expansion,function in [('F_Cu.gtl',0,'SMDPad,CuDef'),('F_Mask.gts',MASK_EXPANSION,'Material'),('F_Paste.gtp',0,'Material')]:
                source_layer={'F_Mask.gts':'F.Mask','F_Paste.gtp':'F.Paste'}.get(name)
                if source_layer and source_layer not in pad.get('layers',['F.Cu','F.Mask','F.Paste']):continue
                w,h=pad['width']+2*expansion,pad['height']+2*expansion
                if pad['shape']=='roundrect':master=RoundedRectangle(w,h,pad['radius']+expansion,function)
                else:master=Rectangle(w,h,function)
                layers[name].add_pad(master,xy(center),-rotation)
        for aperture in fp.get('paste_apertures',[]):
            center=transform([aperture['x'],aperture['y']],at,rotation)
            if aperture['shape']=='roundrect':master=RoundedRectangle(aperture['width'],aperture['height'],aperture['radius'],'Material')
            elif aperture['shape']=='rect':master=Rectangle(aperture['width'],aperture['height'],'Material')
            else:raise ValueError('unsupported paste aperture shape')
            layers['F_Paste.gtp'].add_pad(master,xy(center),-rotation)
        for a,b in text_lines(c['ref'],fp['reference']):
            silk(transform(a,at,rotation),transform(b,at,rotation))
        for line in fp['silk']:
            silk(transform(line[:2],at,rotation),transform(line[2:],at,rotation))
        for polygon in fp.get('silk_polygons',[]):
            points=clip_polygon([transform(p,at,rotation) for p in polygon['points']],width,height)
            if len(points)<3:continue
            if polygon['fill']=='solid':
                path=GerberPath();path.moveto(xy(points[0]))
                for point in points[1:]+points[:1]:path.lineto(xy(point))
                layers['F_SilkS.gto'].add_region(path,'Legend')
            for a,b in zip(points,points[1:]+points[:1]):silk(a,b)
    vias=[];seen=set()
    for route in report['checks']['routes']:
        # Stale copper is intentionally included only in review archives and flagged in the report.
        for i,(a,b) in enumerate(zip(route['points'],route['points'][1:])):
            name='F_Cu.gtl' if route['layers'][i]=='F.Cu' else 'B_Cu.gbl'
            if a!=b:layers[name].add_trace_line(xy(a),xy(b),route['width'],'Conductor')
        for i in range(1,len(route['points'])-1):
            if route['layers'][i-1]==route['layers'][i]:continue
            at=route['points'][i];key=(*at,route['via_diameter'],route['via_drill'])
            if key in seen:continue
            seen.add(key);via={'at':at,'diameter':route['via_diameter'],'drill':route['via_drill']};vias.append(via)
            for name in ('F_Cu.gtl','B_Cu.gbl'):layers[name].add_pad(Circle(via['diameter'],'ViaPad'),xy(at))
    # Remove silk under pad mask openings plus an extra 0.10 mm margin.
    for item in pads:
        pad=item['pad'];margin=MASK_EXPANSION+SILK_CLEARANCE
        layers['F_SilkS.gto'].add_pad(Rectangle(pad['width']+2*margin,pad['height']+2*margin,'Legend',negative=True),xy(item['at']),item['angle'])
    # Plot the closed profile in the same common coordinate frame.
    for a,b in zip(layout['outline'],layout['outline'][1:]+layout['outline'][:1]):
        layers['Edge_Cuts.gm1'].add_trace_line(xy(a),xy(b),.05,'Profile')
    files={name:gerber_text(layer).encode('ascii') for name,layer in layers.items()}
    files['PTH.drl']=drill_file(vias,height).encode('ascii')
    return files,len(vias)


def build(data,mode='fabrication'):
    if data['views']['pcb'].get('native'):
        from . import pcb_native
        return pcb_native.export(data, mode)
    if mode not in ('fabrication','review'):raise ValueError('unknown export mode')
    data=deepcopy(data);report=preflight(data)
    if not report['outline_valid']:raise ValueError(report['blockers'][0])
    if mode=='fabrication' and not report['ready']:raise ValueError('Export blocked: '+' '.join(report['blockers']))
    layout=data['views']['pcb'];width,height=layout['outline'][1][0],layout['outline'][2][1]
    xy=lambda p:(float(p[0]),float(height-p[1]))
    placements=[]
    for c in data['components']:
        fid=layout['assignments'].get(c['id']);at=layout['placements'].get(c['id'])
        if fid not in pcb.LIBRARY or not at:continue
        rotation=layout['rotations'].get(c['id'],0)
        if rotation not in (0,90,180,270):raise ValueError('unsupported footprint rotation')
        placements.append([c['ref'],fid,*xy(at),(-rotation)%360,'top'])
    if pp_eda.available():
        files,via_count=_core_cam(data,report)
    else:
        files,via_count=_python_cam(data,report,layout,width,height)
    output=io.StringIO(newline='');csvwriter=csv.writer(output)
    csvwriter.writerow(['Reference','Footprint','X_mm','Y_mm','Rotation_CCW_deg','Side']);csvwriter.writerows(placements)
    files['placement.csv']=output.getvalue().encode('utf8')
    public={k:v for k,v in report.items() if k!='checks'}
    public.update({'mode':mode,'project_id':data['id'],'project_name':data['name'],
                   'created_utc':datetime.now(timezone.utc).isoformat(),'generator':'Peripheral Pretender '+VERSION,
                   'board_mm':[width,height],'copper_layers':2,'units':'mm',
                   'coordinates':'Common top-view frame: X unchanged, Y = board height - editor Y. Bottom layers are not mirrored.',
                   'mask_expansion_mm':MASK_EXPANSION,'cam_engine':('pp-eda '+pp_eda.version() if pp_eda.available() else 'python'),'via_count':via_count,
                   'file_sha256':{name:hashlib.sha256(contents).hexdigest() for name,contents in files.items()}})
    files['export-report.json']=json.dumps(public,indent=2,ensure_ascii=True).encode('utf8')
    text=['PERIPHERAL PRETENDER - '+mode.upper()+' EXPORT',
          'REVIEW ONLY - INCOMPLETE BOARD; DO NOT ORDER FROM THIS ZIP.' if mode=='review' else 'Passed the implemented export checks; review CAM files before ordering.',
          f'Board: {width} x {height} mm; 2 copper layers; {via_count} plated via holes.',
          '', 'BLOCKERS:',*(report['blockers'] or ['None in the implemented checks.']),
          '', 'NOTES:',*report['warnings'],
          '',public['coordinates'],
          'F_Cu/B_Cu: copper. F_Mask/B_Mask: negative mask opening images. F_Paste: SMD paste.',
          'F_SilkS: top legend with reference labels; pad openings are cleared from legend.',
          'Edge_Cuts: closed rectangular board profile, center of 0.05 mm outline stroke.',
          'PTH.drl: metric absolute decimal XNC drills; plated through vias only; no NPTH/slots.',
          'placement.csv: footprint origins, not a complete vendor-specific assembly file.',
          'No CAD netlist test file, soldermask-web, drill/annular-ring, courtyard, impedance or stackup validation.',
          'Fabricator must confirm process limits, thickness, material, copper weight and finish.']
    files['README.txt']='\n'.join(text).encode('utf8')
    archive=io.BytesIO()
    with zipfile.ZipFile(archive,'w',compression=zipfile.ZIP_DEFLATED) as z:
        for name,contents in files.items():z.writestr(name,contents)
    slug=re.sub('[^A-Za-z0-9_-]+','-',data['name']).strip('-')[:60] or 'board'
    return archive.getvalue(),('REVIEW-' if mode=='review' else '')+slug+'-manufacturing.zip',public
