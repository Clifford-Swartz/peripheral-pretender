// PCB placement shares circuit pin identities; coordinates are millimetres.
'use strict';
const PCB=(()=>{
  const $=id=>document.getElementById(id);
  let project=null,selected=null,drag=null,box=[-8,-8,66,56],lastProject=null,routeMode=false,draft=null,cursor=null,chosenRoute=null,saving=false,setupSeeded=false,nativeHash=null,nativeRef=null;
  const probeModel=new PCBProbe.Model();
  const probeHistory=new PCBProbe.History();
  let probe=null,probeSession=null,probeBindingKey='';
  const probeBinding=()=>project?.pcb_probe_bindings?.[probe?.owner]?.[probe?.number]||(probe?{status:'unmapped'}:null);
  function probeNet(){
    const binding=probeBinding();
    if(!probe)return null;
    if(project.views.pcb.native)return binding?.net||null;
    const pin=project.pcb_pin_maps[probe.owner]?.[probe.number];
    return project.nets.find(n=>n.pins.includes(pin))?.id||null;
  }
  function historyDraw(now){
    const chart=$('pcb-probe-trace');chart.replaceChildren();
    const view=probeHistory.view(now);
    for(const [level,y] of [['HIGH',10],['LOW',38]]){
      chart.append(el('text',{x:1,y:y+3,fill:'#91a8b5','font-size':8},level));
      chart.append(el('line',{x1:32,y1:y,x2:392,y2:y,stroke:'#29424c','stroke-width':.5}));
    }
    for(const points of view.paths)chart.append(el('polyline',{points:points.map(([x,y])=>`${x+32},${y}`).join(' '),fill:'none',stroke:'#65ffe0','stroke-width':1.5}));
    if(!view.paths.length)chart.append(el('text',{x:45,y:27,fill:'#91a8b5','font-size':10},'Waiting for a digital sample'));
    $('pcb-probe-history-title').textContent=`Sampled digital history · last 10 s · ${view.changes} observed change${view.changes===1?'':'s'}`;
    chart.setAttribute('aria-label',`Digital signal history over the last 10 seconds: ${view.changes} observed changes. Host arrival times.`);
  }
  function probeReadout(){
    const binding=probeBinding(),key=JSON.stringify([probe,binding]);
    if(key!==probeBindingKey){probeHistory.clear();probeBindingKey=key;}
    const reading=probeModel.read(binding),nav=project?PCBProbe.navigation(binding,project):{};
    $('pcb-probe-pad').textContent=probe?`${binding?.reference||probe.owner} pad ${probe.number}${binding?.name?' · '+binding.name:''}${binding?.net?' · '+binding.net:''}`:'Pad signal';
    $('pcb-probe-value').textContent=reading.text;
    $('pcb-probe-clear').hidden=!probe;
    $('pcb-probe-circuit').hidden=$('pcb-probe-simulation').hidden=!probe;
    $('pcb-probe-circuit').disabled=!nav.net;$('pcb-probe-simulation').disabled=!nav.gpio;
    $('pcb-probe-simulation').textContent=nav.gpio?`Show ${nav.gpio.slice(4)} in Simulation`:'Show GPIO in Simulation';
    $('pcb-probe-history').hidden=!probe;
    const now=performance.now();if(probe)probeHistory.record(reading.level,now);historyDraw(now);
    $('simulation-probe').hidden=!probe||!nav.gpio;
    $('simulation-probe-pin').textContent=nav.gpio?`PCB probe · ${nav.gpio.slice(4)}`:'';
    $('simulation-probe-value').textContent=reading.text;
  }
  function probeCopper(shape,net,type){
    shape.dataset.copperKind=type;
    if(net)shape.dataset.probeNet=net;
    const active=probeNet();
    if(active)shape.classList.add(net===active?'pcb-probe-net':'pcb-net-dim');
  }
  function probePathSummary(){
    const nodes=[...$('pcb-svg').querySelectorAll('.pcb-probe-net')],counts={pad:0,track:0,via:0};
    for(const node of nodes)if(node.dataset.copperKind in counts)counts[node.dataset.copperKind]++;
    $('pcb-probe-path').textContent=probeNet()?`${counts.pad} pads · ${counts.track} segments · ${counts.via} vias visible`:'';
  }
  function probePad(shape,owner,number,label){
    shape.dataset.probeOwner=owner;shape.dataset.probePad=number;
    shape.setAttribute('role','button');shape.setAttribute('tabindex','0');shape.setAttribute('aria-label',label);
    if(probe?.owner===owner&&probe.number===number)shape.classList.add('pcb-probed');
    const choose=e=>{e.preventDefault();e.stopPropagation();probe={owner,number};if(project.views.pcb.native)nativeRef=owner;controls();draw();probeReadout();};
    shape.addEventListener('pointerdown',e=>{if(!routeMode){e.preventDefault();e.stopPropagation();}});
    shape.addEventListener('click',e=>{if(!routeMode)choose(e);});
    shape.addEventListener('keydown',e=>{if(e.key==='Enter'||e.key===' '){choose(e);}});
  }
  const el=(name,attrs={},text)=>{const e=document.createElementNS('http://www.w3.org/2000/svg',name);for(const [k,v] of Object.entries(attrs))e.setAttribute(k,v);if(text!==undefined)e.textContent=text;return e;};
  const visible=id=>$(id).checked;
  const snap=n=>Math.round(n/Number($('pcb-grid').value))*Number($('pcb-grid').value);
  const transform=(p,at,rotation)=>{const a=rotation*Math.PI/180;return [at[0]+p[0]*Math.cos(a)-p[1]*Math.sin(a),at[1]+p[0]*Math.sin(a)+p[1]*Math.cos(a)];};
  function point(e){const p=$('pcb-svg').createSVGPoint();p.x=e.clientX;p.y=e.clientY;return p.matrixTransform($('pcb-svg').getScreenCTM().inverse());}
  async function edit(action,args={}){
    if(saving)return false;saving=true;$('pcb-error').textContent='';
    try{await Panels.request({type:'pcb-edit',action,...args});return true;}
    catch(e){$('pcb-error').textContent=e.message;draw();return false;}
    finally{saving=false;}
  }
  function routingControls(){
    $('pcb-route-mode').setAttribute('aria-pressed',String(routeMode));
    $('pcb-route-cancel').hidden=!draft;
    $('pcb-route-delete').disabled=!chosenRoute;
    $('pcb-active-layer').textContent=draft?.layer||'F.Cu';
    $('pcb-route-hint').textContent=draft?'Click waypoints or a matching pad; V adds a via; Backspace undoes a bend; Escape cancels.':routeMode?'Click a pad to start a track.':'Drag footprints to place; click a track to select it.';
  }
  async function routePad(pin,at){
    if(saving)return;
    const net=project.nets.find(n=>n.pins.includes(pin));
    if(!net){$('pcb-error').textContent='Connect this pad in Circuit first.';return;}
    if(!draft){draft={a:pin,net:net.id,points:[at],layers:[],layer:'F.Cu',width:Number($('pcb-track-width').value)};chosenRoute=null;}
    else{
      if(net.id!==draft.net){$('pcb-error').textContent='Choose a pad on the same circuit net.';return;}
      if(draft.a===pin)return;
      const ok=await edit('route',{a:draft.a,b:pin,points:[...draft.points,at],layers:[...draft.layers,draft.layer],width:draft.width});
      if(ok)draft=null;
    }
    routingControls();draw();
  }
  function waypoint(at,via=false){
    if(!draft||saving)return;
    const last=draft.points.at(-1);
    if(Math.hypot(at[0]-last[0],at[1]-last[1])<.001){$('pcb-error').textContent='Move the pointer away from the last waypoint first.';return;}
    draft.points.push(at);draft.layers.push(draft.layer);
    if(via)draft.layer=draft.layer==='F.Cu'?'B.Cu':'F.Cu';
    routingControls();draw();
  }
  function controls(){
    const routed=project.pcb_routed_report||{enabled:false,blockers:[],circuits:{},split_nets:[]};
    $('pcb-routed-mode').checked=routed.enabled;
    $('pcb-routed-mode').disabled=!project.views.pcb.native||(!routed.enabled&&routed.blockers.length>0);
    const circuits=Object.values(routed.circuits),disconnected=circuits.filter(c=>!c.connected);
    $('pcb-routed-status').textContent=project.views.pcb.native?
      `${routed.enabled?'Routed digital simulation':'Intended circuit simulation'} · ${routed.split_nets.length} split PCB nets${routed.enabled?' · '+(disconnected.length?disconnected.map(c=>c.name+' disconnected ('+c.roles.filter(r=>!r.connected).map(r=>r.role.toUpperCase()).join(', ')+')').join('; '):'peripheral signal paths connected'):''}${routed.blockers.length?' · '+routed.blockers.join(' '):''}`:'';
    $('pcb-routed-status').title=routed.scope||'';
    if(routed.enabled)$('pcb-routed-status').textContent+=' · digital models only; attachment changes restart firmware';
    const counts={mapped:0,no_connect:0,mechanical:0,unmapped:0,stale:0,conflict:0};
    if(project.views.pcb.native){
      for(const c of project.views.pcb.native.design.components)for(const pad of c.footprint?.pads||[]){
        if(!pad.layers?.some(layer=>layer.endsWith('.Cu')))continue;
        const status=project.pcb_probe_bindings?.[c.reference]?.[pad.number]?.status||'unmapped';counts[status]=(counts[status]||0)+1;
      }
      const electrical=Object.values(counts).reduce((a,b)=>a+b,0)-counts.no_connect-counts.mechanical;
      $('pcb-probe-coverage').textContent=`${counts.mapped}/${electrical} electrical pads mapped · ${counts.no_connect} intentionally unconnected · ${counts.mechanical} mechanical holes`;
      const report=project.pcb_probe_report;
      if(report){
        $('pcb-probe-coverage').textContent+=' · automatic';
        const missing=report.missing_model_profiles.length+report.unqualified_components.length;
        if(missing)$('pcb-probe-coverage').textContent+=` · ${missing} missing model definitions`;
        $('pcb-probe-coverage').title=`Bindings regenerate from circuit identities and model definitions. ${report.gaps.length} unresolved terminals; ${report.unavailable_electrical_models.length} terminals have explicit electrical model limits. Definition revision ${report.catalog_sha256.slice(0,12)}.`;
      }
    }else $('pcb-probe-coverage').textContent='';
    const native=project.views.pcb.native;
    $('pcb-caption-help').textContent=native?' · Click pads to probe; drag footprint bodies to move; wheel to zoom.':' · Click pads to probe; drag bodies to place; wheel to zoom.';
    $('pcb-route-via').disabled=!!native;
    $('pcb-native-controls').hidden=!native;
    $('pcb-routing-controls').hidden=!!native;
    if(native){
      $('pcb-setup').hidden=true;$('pcb-states').hidden=true;
      const report=project.pcb_native_report||{},drc=report.drc||{},parts=native.design.components.filter(c=>c.placement&&c.footprint);
      if(!parts.some(c=>c.reference===nativeRef))nativeRef=parts[0]?.reference||null;
      const select=$('pcb-native-part');select.replaceChildren();
      for(const c of parts){const option=document.createElement('option');option.value=c.reference;option.textContent=`${c.reference} · ${c.value}`;select.append(option);}
      select.value=nativeRef||'';
      const chosen=parts.find(c=>c.reference===nativeRef);
      for(const [id,index] of [['pcb-native-x',0],['pcb-native-y',1]])if(document.activeElement!==$(id))$(id).value=chosen?chosen.placement.at[index]/1e6:'';
      $('pcb-native-place').disabled=$('pcb-native-rotate').disabled=!chosen;
      $('pcb-native-undo').disabled=!report.undo_available;$('pcb-native-redo').disabled=!report.redo_available;
      $('pcb-native-delete').disabled=!chosenRoute;
      const trackPicker=$('pcb-native-track');trackPicker.replaceChildren(new Option('Select track…',''));
      for(const t of native.design.board.tracks)trackPicker.add(new Option(`${t.net} · ${t.layer} · ${t.start.map(v=>(v/1e6).toFixed(2)).join(',')} → ${t.end.map(v=>(v/1e6).toFixed(2)).join(',')}`,t.uuid));
      trackPicker.value=chosenRoute||'';
      $('pcb-issues-title').textContent=`Rust DRC: ${drc.errors||0} errors · ${drc.unrouted||0} unrouted · ${drc.warnings||0} warnings · jlcpcb-2layer-1oz`;
      $('pcb-issues').replaceChildren();
      for(const message of report.blockers||[]){const row=document.createElement('p');row.textContent=message;$('pcb-issues').append(row);}
      for(const issue of (drc.violations||[]).slice(0,100)){
        const row=document.createElement('button');row.textContent=`${issue.severity}: ${issue.message}`;
        row.onclick=()=>{box=[issue.at[0]/1e6-8,issue.at[1]/1e6-8,16,16];draw();};$('pcb-issues').append(row);
      }
      return;
    }
    $('pcb-setup').hidden=false;$('pcb-route-mode').disabled=false;
    const c=project.components.find(c=>c.id===selected),options=$('pcb-footprint');options.replaceChildren();
    const empty=document.createElement('option');empty.value='';empty.textContent='Unassigned';options.append(empty);
    for(const id of project.pcb_options[c?.id]||[]){const o=document.createElement('option');o.value=id;o.textContent=id;options.append(o);}
    options.value=project.views.pcb.assignments[c?.id]||'';
    $('pcb-selected').textContent=c?`${c.ref} · ${c.name}`:'Choose a component';
    $('pcb-assign').disabled=!c;$('pcb-rotate').disabled=!c||!c.footprint;
    $('pcb-footprint').disabled=!c;
    states();
    $('pcb-assignment-note').textContent=!c?'Select a component to assign its land pattern.':
      (project.pcb_options[c.id]||[]).length?'Choose the physical package you will fit.':
      'No matching footprint bundled for this component yet.';
    routingControls();
    // Open the setup while there is something to set up: not for a prototype with nothing that has a footprint
    if(!setupSeeded){$('pcb-setup').open=(!project.views.pcb.outline.length||!Object.keys(project.views.pcb.assignments).length)&&Object.values(project.pcb_options||{}).some(o=>o.length);setupSeeded=true;}
    const issues=project.pcb_routing?.violations||[];
    $('pcb-issues-title').textContent=`Copper checks: ${issues.length} issue${issues.length===1?'':'s'} · 0.2 mm clearance`;
    const list=$('pcb-issues');list.replaceChildren();
    for(const issue of issues.slice(0,100)){const row=document.createElement('button');row.textContent=issue.message;row.onclick=()=>{box=[issue.at[0]-10,issue.at[1]-10,20,20];draw();};list.append(row);}
    const outline=project.views.pcb.outline;
    if(outline.length&&!['pcb-width','pcb-height'].includes(document.activeElement?.id)){
      $('pcb-width').value=outline[1][0];$('pcb-height').value=outline[2][1];
    }
  }
  // Every component has a state here, placed or not: a dev board or a Click
  // has no footprint and says so (a PCB starts from the chip), with the
  // step that turns a prototype into a board.
  const STATE_NAMES={placed:'Placed',unassigned:'Needs a footprint','no-footprint':'No footprint yet',prototype:'Prototype only'};
  function states(){
    const panel=$('pcb-states'),all=project.pcb_states||{};panel.replaceChildren();
    const placed=project.components.filter(c=>all[c.id]?.state==='placed').length;
    const prototypes=project.components.filter(c=>all[c.id]?.state==='prototype');
    panel.classList.toggle('nothing-placed',!placed&&!!project.components.length);
    panel.hidden=!project.components.length;
    const head=document.createElement('div');head.className='pcb-states-head';
    const title=document.createElement('b'),note=document.createElement('p');
    if(prototypes.length){
      title.textContent=placed?'Some of this cannot go on a PCB':'This is a prototype, not a board yet';
      note.textContent='A dev board and a Click are whole boards: they have no footprint. A PCB starts from the chip, with the circuit its data sheet asks for, and each Click becomes its core circuit. The nets stay, pin for pin, so the same firmware runs.';
    }else{
      title.textContent=`${placed} of ${project.components.length} on the board`;
      note.textContent=project.design?`Product design: ${project.design.device.toUpperCase()} ${project.design.package}.`:'';
    }
    head.append(title,note);panel.append(head);
    const order=['prototype','no-footprint','unassigned','placed'];
    const list=[...project.components].sort((a,b)=>order.indexOf(all[a.id]?.state)-order.indexOf(all[b.id]?.state));
    for(const c of list){
      const s=all[c.id];if(!s)continue;
      const card=document.createElement('div');card.className='pcb-state '+s.state+(c.id===selected?' selected':'');
      card.dataset.component=c.id;card.dataset.state=s.state;card.tabIndex=0;
      const name=document.createElement('b');name.textContent=c.ref+' · '+c.name.replace(/\s*\(.*$/,'');
      const chip=document.createElement('span');chip.className='pcb-state-chip';chip.textContent=s.state==='prototype'?s.label:STATE_NAMES[s.state];
      const detail=document.createElement('p');detail.textContent=s.detail;
      card.append(name,chip,detail);
      card.onclick=e=>{if(e.target.closest('button'))return;if(s.state==='unassigned')$('pcb-setup').open=true;Studio.selectComponent(c.id);};
      if(s.action){
        const act=document.createElement('button');act.textContent=s.action.label;act.disabled=!s.action.enabled;
        act.title=s.action.why||'';act.dataset.action=s.action.id;card.append(act);
        if(s.action.id==='make-board'&&s.action.enabled)act.onclick=()=>{if(confirm('Make a board from this prototype? The workspace becomes the product design; the prototype is kept in a file beside it.'))send({type:'make-board',twin:s.action.twin});};
        const why=document.createElement('small');why.textContent=s.action.why||'';card.append(why);
        if(s.action.example){
          const show=document.createElement('button');show.textContent='Open the example: '+s.action.example.name;
          show.dataset.example=s.action.example.id;
          show.onclick=()=>{if(confirm('Open the example board? It replaces what is on the workspace now.'))send({type:'template',id:s.action.example.id});};
          card.append(show);
        }
      }
      panel.append(card);
    }
    for(const x of project.design?.pending||[]){
      const card=document.createElement('div');card.className='pcb-state pending';card.dataset.state='pending';
      const name=document.createElement('b');name.textContent=x.ref+' · '+x.role;
      const chip=document.createElement('span');chip.className='pcb-state-chip';chip.textContent='Not placed';
      const detail=document.createElement('p');detail.textContent=x.why+'. '+x.source;
      card.append(name,chip,detail);panel.append(card);
    }
  }
  function nativeFit(){
    const pts=project.views.pcb.native.design.board.outline.map(p=>p.map(v=>v/1e6));
    const xs=pts.map(p=>p[0]),ys=pts.map(p=>p[1]);
    box=[Math.min(...xs)-4,Math.min(...ys)-4,Math.max(...xs)-Math.min(...xs)+8,Math.max(...ys)-Math.min(...ys)+8];
  }
  function nativeAction(action,args={}){
    const native=project.views.pcb.native;
    return edit(action,{revision:native.revision||0,session:native.session||native.original_sha256||native.sha256,...args});
  }
  function nativePlace(at,rotation){
    const c=project.views.pcb.native.design.components.find(c=>c.reference===nativeRef);
    if(!c)return;
    return nativeAction('native-edit',{command:{type:'place_footprint',reference:nativeRef,at:at.map(v=>Math.round(v*1e6)),rotation:rotation??(c.placement.rotation||0)}});
  }
  function primitive(shape,attrs){
    const pts=shape.points.map(p=>p.map(v=>v/1e6)),r=shape.radius/1e6;
    if(pts.length===1)return el('circle',{cx:pts[0][0],cy:pts[0][1],r,...attrs});
    if(pts.length===2){
      const [a,b]=pts,dx=b[0]-a[0],dy=b[1]-a[1],length=Math.hypot(dx,dy);
      // A filled capsule has a real hit/focus box, including horizontal and
      // vertical pads. A stroked line's geometry has zero width or height.
      return el('rect',{x:a[0]-r,y:a[1]-r,width:length+2*r,height:2*r,rx:r,
        transform:`rotate(${Math.atan2(dy,dx)*180/Math.PI} ${a[0]} ${a[1]})`,...attrs});
    }
    return el('polygon',{points:pts.map(p=>p.join(',')).join(' '),...attrs,...(r?{stroke:attrs.fill,'stroke-width':2*r,'stroke-linejoin':'round'}:{})});
  }
  function drawNative(svg){
    const report=project.pcb_native_report||{},scene=report.scene,d=project.views.pcb.native.design;
    if(!scene){$('pcb-summary').textContent='Loading Rust board geometry…';return;}
    const mm=v=>v/1e6,xy=p=>p.map(mm),groups=new Map();
    svg.append(el('polygon',{points:scene.outline.map(p=>xy(p).join(',')).join(' '),fill:'#14332c',stroke:visible('pcb-layer-edge')?'#c4d7b3':'none','stroke-width':.12}));
    const tracks=el('g'),parts=el('g'),silk=el('g',{'pointer-events':'none'});svg.append(tracks,parts,silk);
    for(const c of scene.components){
      const g=el('g',{'data-native-component':c.reference,class:'pcb-footprint'+(c.reference===nativeRef?' selected':'')});
      if(drag?.nativeRef===c.reference)g.setAttribute('transform',`translate(${drag.at[0]-drag.origin[0]} ${drag.at[1]-drag.origin[1]})`);
      const [x0,y0,x1,y1]=c.bounds.map(mm);
      g.append(el('rect',{x:x0-.2,y:y0-.2,width:x1-x0+.4,height:y1-y0+.4,class:'pcb-placement-hit'}));
      g.append(el('title',{},`${c.reference} · ${c.value}`));
      g.onpointerdown=e=>{
        if(e.button!==0||saving)return;e.stopPropagation();e.preventDefault();nativeRef=c.reference;chosenRoute=null;
        const p=point(e),at=xy(c.placement.at);drag={nativeRef:c.reference,start:p,origin:at,at:[...at],moved:false};svg.setPointerCapture(e.pointerId);controls();draw();
      };
      groups.set(c.reference,g);parts.append(g);
    }
    for(const cut of scene.cutouts){const parent=cut.reference?groups.get(cut.reference):svg;
      parent?.append(el('polygon',{points:cut.points.map(p=>xy(p).join(',')).join(' '),fill:'#101c21',stroke:visible('pcb-layer-edge')?'#c4d7b3':'none','stroke-width':.12,'pointer-events':'none'}));}
    const painted=new Set();
    for(const layer of ['back','front']){
      if(!visible(layer==='front'?'pcb-layer-copper':'pcb-layer-bottom'))continue;
      for(const item of scene.copper.filter(c=>c[layer])){
        const key=item.item,part=key.type==='pad'?groups.get(key.reference):null;
        const identity=JSON.stringify(key);
        if(painted.has(identity))continue;painted.add(identity);
        const color=item.net&&item.net===probeNet()?'#65ffe0':key.type==='pad'?(key.reference===nativeRef?'#fff1a4':'#d3b778'):key.type==='via'?'#c8ba74':key.uuid===chosenRoute?'#fff1a4':layer==='front'?'#dc685e':'#6288df';
        const shape=primitive(item.shape,{fill:color});shape.append(el('title',{},`${item.net} · ${layer==='front'?'F.Cu':'B.Cu'}`));
        probeCopper(shape,item.net,key.type);
        if(key.type==='pad')probePad(shape,key.reference,key.number,`${key.reference} pad ${key.number} · ${item.net||'unconnected'}`);
        if(key.type==='track'){
          shape.dataset.nativeTrack=key.uuid;shape.dataset.layer=layer==='front'?'F.Cu':'B.Cu';
          const select=e=>{e.stopPropagation();chosenRoute=key.uuid;controls();draw();};
          shape.onpointerdown=e=>e.stopPropagation();shape.onclick=select;
          const a=item.shape.points[0],b=item.shape.points.at(-1);
          const hit=el('line',{x1:mm(a[0]),y1:mm(a[1]),x2:mm(b[0]),y2:mm(b[1]),class:'pcb-track-hit','stroke-width':Math.max(.7,2*item.shape.radius/1e6)});
          hit.onpointerdown=e=>e.stopPropagation();hit.onclick=select;tracks.append(shape,hit);
        }else{if(key.type==='via')shape.dataset.nativeVia=key.uuid;(part||tracks).append(shape);}
      }
    }
    for(const hole of scene.holes){
      const parent=hole.item.type==='pad'?groups.get(hole.item.reference):tracks;
      parent?.append(primitive(hole.shape,{fill:'#101c21','pointer-events':'none'}));
    }
    if(visible('pcb-layer-silk')){
      for(const stroke of scene.strokes.filter(s=>s.front)){
        const line=el('line',{x1:mm(stroke.start[0]),y1:mm(stroke.start[1]),x2:mm(stroke.end[0]),y2:mm(stroke.end[1]),stroke:'#ddebdc','stroke-width':mm(stroke.width),'stroke-linecap':'round','pointer-events':'none'});
        (groups.get(stroke.reference)||silk).append(line);
      }
      for(const region of scene.regions.filter(s=>s.front))(groups.get(region.reference)||silk).append(el('polygon',{points:region.points.map(p=>xy(p).join(',')).join(' '),fill:'#ddebdc','pointer-events':'none'}));
    }
    for(const issue of (report.drc?.violations||[]).filter(v=>v.severity==='error').slice(0,100))svg.append(el('circle',{cx:mm(issue.at[0]),cy:mm(issue.at[1]),r:.7,class:'pcb-issue-marker'}));
    $('pcb-summary').textContent=`Rust PCB · ${d.components.length} footprints · ${d.board.tracks.length} track segments · ${d.board.vias.length} vias · revision ${project.views.pcb.native.revision||0}`;
    svg.setAttribute('viewBox',box.join(' '));
  }
  function draw(){
    if(!project||Panels.isDock)return;
    const svg=$('pcb-svg');svg.replaceChildren();
    if(project.views.pcb.native){drawNative(svg);probePathSummary();return;}
    const pcb=project.views.pcb,outline=pcb.outline;
    const defs=el('defs'),pattern=el('pattern',{id:'pcb-dots',width:1,height:1,patternUnits:'userSpaceOnUse'});
    pattern.append(el('circle',{cx:0,cy:0,r:.035,fill:'#435663'}));defs.append(pattern);svg.append(defs);
    svg.append(el('rect',{x:box[0],y:box[1],width:box[2],height:box[3],fill:'url(#pcb-dots)'}));
    const dimensions=outline.length?[outline[1][0],outline[2][1]]:[50,40];
    svg.append(el('rect',{x:0,y:0,width:dimensions[0],height:dimensions[1],rx:.3,fill:outline.length?'#14332c':'#172825',stroke:visible('pcb-layer-edge')?'#c4d7b3':'none','stroke-width':.18,'stroke-dasharray':outline.length?'':'1 1'}));
    const air=el('g',{class:'pcb-airwires'}),copper=el('g'),parts=el('g');svg.append(air,copper,parts);
    const net=project.nets.find(n=>n.id===selected),netPins=new Set(net?.pins||[]);
    const locations=new Map();let outside=0,placed=0;
    for(const c of project.components){
      const fp=project.pcb_library[pcb.assignments[c.id]],saved=pcb.placements[c.id];if(!fp||!saved)continue;
      placed++;
      const at=drag?.component===c.id?drag.at:saved,angle=pcb.rotations[c.id]||0;
      const group=el('g',{'data-pcb-component':c.id,class:'pcb-footprint'+(c.id===selected?' selected':''),transform:`translate(${at[0]} ${at[1]}) rotate(${angle})`});
      const bounds=fp.pads.reduce((b,p)=>[Math.min(b[0],p.x-p.width/2),Math.min(b[1],p.y-p.height/2),Math.max(b[2],p.x+p.width/2),Math.max(b[3],p.y+p.height/2)],[0,0,0,0]);
      group.append(el('rect',{x:bounds[0]-.6,y:bounds[1]-.6,width:bounds[2]-bounds[0]+1.2,height:bounds[3]-bounds[1]+1.2,class:'pcb-placement-hit'}));
      let offboard=false;
      for(const pad of fp.pads){
        const pin=project.pcb_pin_maps[c.id]?.[pad.number],world=transform([pad.x,pad.y],at,angle);
        if(pin)locations.set(pin,world);
        const half=[pad.width/2,pad.height/2];
        for(const x of [-half[0],half[0]])for(const y of [-half[1],half[1]]){
          const q=transform([pad.x+x,pad.y+y],at,angle);
          if(q[0]<0||q[1]<0||q[0]>dimensions[0]||q[1]>dimensions[1])offboard=true;
        }
        if(visible('pcb-layer-copper')){
          const rect=el('rect',{x:pad.x-pad.width/2,y:pad.y-pad.height/2,width:pad.width,height:pad.height,rx:pad.shape==='roundrect'?.08:0,class:'pcb-pad'+(draft&&project.nets.find(n=>n.id===draft.net)?.pins.includes(pin)?' route-target':'')+(netPins.has(pin)?' net-selected':''),'data-pcb-pad':pin});
          rect.addEventListener('pointerdown',e=>{if(!routeMode)return;e.preventDefault();e.stopPropagation();routePad(pin,world);});
          const net=project.nets.find(n=>n.pins.includes(pin));
          rect.append(el('title',{},`${c.ref} pad ${pad.number} · ${net?.name||'unconnected'}`));group.append(rect);
          probePad(rect,c.id,pad.number,`${c.ref} pad ${pad.number} · ${net?.name||'unconnected'}`);
          probeCopper(rect,net?.id,'pad');
        }
      }
      if(offboard)outside++;
      if(visible('pcb-layer-silk')){
        for(const line of fp.silk)group.append(el('line',{x1:line[0],y1:line[1],x2:line[2],y2:line[3],class:'pcb-silk'}));
        for(const polygon of fp.silk_polygons||[])group.append(el('polygon',{points:polygon.points.map(p=>p.join(',')).join(' '),fill:polygon.fill==='solid'?'#d7e9d9':'none',class:'pcb-silk'}));
        group.append(el('text',{x:fp.reference[0],y:fp.reference[1],class:'pcb-reference','text-anchor':'middle'},c.ref));
      }
      group.addEventListener('pointerdown',e=>{
        if(e.button!==0||routeMode)return;e.stopPropagation();e.preventDefault();svg.setPointerCapture(e.pointerId);
        const p=point(e);drag={component:c.id,start:p,origin:[...saved],at:[...saved],moved:false};
      });parts.append(group);
    }
    for(const route of project.pcb_routing?.routes||[]){
      const points=route.points.map((p,i)=>i===0?locations.get(route.a)||p:i===route.points.length-1?locations.get(route.b)||p:p);
      for(let i=0;i<points.length-1;i++){
        const layer=route.layers[i];if(!visible(layer==='F.Cu'?'pcb-layer-copper':'pcb-layer-bottom'))continue;
        const a=points[i],b=points[i+1],line=el('line',{x1:a[0],y1:a[1],x2:b[0],y2:b[1],class:'pcb-track '+(layer==='F.Cu'?'front':'back')+(chosenRoute===route.id?' selected':'')+(net&&route.net===net.id?' net-selected':''),'stroke-width':route.width,'data-pcb-route':route.id});
        line.append(el('title',{},`${layer} · ${route.width} mm`));
        probeCopper(line,route.net,'track');
        line.onpointerdown=e=>{e.stopPropagation();};
        line.onclick=e=>{e.stopPropagation();if(routeMode)return;chosenRoute=route.id;routingControls();draw();if(route.net)Studio.selectNet(route.net);};
        const hit=el('line',{x1:a[0],y1:a[1],x2:b[0],y2:b[1],class:'pcb-track-hit','stroke-width':Math.max(route.width,.8),'data-pcb-route':route.id});
        hit.onpointerdown=e=>e.stopPropagation();hit.onclick=line.onclick;
        copper.append(line,hit);
      }
      if(visible('pcb-layer-copper')||visible('pcb-layer-bottom'))for(let i=1;i<points.length-1;i++){
        if(route.layers[i-1]===route.layers[i])continue;const p=points[i];
        const via=el('circle',{cx:p[0],cy:p[1],r:route.via_diameter/2,class:'pcb-via'});via.append(el('title',{},`Via ${route.via_diameter} / ${route.via_drill} mm`));
        probeCopper(via,route.net,'via');
        copper.append(via,el('circle',{cx:p[0],cy:p[1],r:route.via_drill/2,class:'pcb-drill'}));
      }
    }
    if(draft){
      const points=[...draft.points,...(cursor?[[snap(cursor.x),snap(cursor.y)]]:[])];
      for(let i=0;i<points.length-1;i++){const a=points[i],b=points[i+1],layer=draft.layers[i]||draft.layer;
        svg.append(el('line',{x1:a[0],y1:a[1],x2:b[0],y2:b[1],'stroke-width':draft.width,class:'pcb-route-preview '+(layer==='F.Cu'?'front':'back')}));
        if(i&&draft.layers[i-1]!==layer)svg.append(el('circle',{cx:a[0],cy:a[1],r:.3,class:'pcb-via'}));
      }
    }
    for(const issue of project.pcb_routing?.violations||[]){svg.append(el('circle',{cx:issue.at[0],cy:issue.at[1],r:.7,class:'pcb-issue-marker'}));}
    // Airwires connect only copper groups not already joined by valid routes.
    const parents=new Map();
    const find=id=>{if(!parents.has(id))parents.set(id,id);if(parents.get(id)!==id)parents.set(id,find(parents.get(id)));return parents.get(id);};
    const join=(a,b)=>parents.set(find(a),find(b));
    for(const pair of project.pcb_routing?.connections||[])join(...pair);
    // Minimum spanning tree of each net, recalculated during placement.
    let links=0,unmapped=0;
    const supplies=project.nets.filter(n=>n.rails.length).length;
    for(const net of project.nets){
      const pins=net.pins.filter(id=>locations.has(id));
      unmapped+=net.pins.length-pins.length;
      const candidates=[];
      for(let i=0;i<pins.length;i++)for(let j=i+1;j<pins.length;j++){
        const a=locations.get(pins[i]),b=locations.get(pins[j]);
        candidates.push({a,b,pa:pins[i],pb:pins[j],distance:Math.hypot(a[0]-b[0],a[1]-b[1])});
      }
      candidates.sort((a,b)=>a.distance-b.distance);
      for(const edge of candidates){
        if(find(edge.pa)===find(edge.pb))continue;
        join(edge.pa,edge.pb);links++;
        if(visible('pcb-layer-air')){
          const at={x1:edge.a[0],y1:edge.a[1],x2:edge.b[0],y2:edge.b[1]};
          const line=el('line',{...at,class:net.id===selected?'net-selected':''});line.append(el('title',{},net.name));
          // An airwire is a net to pick: the same net lights up in Circuit and Simulation
          const hit=el('line',{...at,class:'pcb-airwire-hit','data-net':net.id});
          hit.onpointerdown=e=>{if(!routeMode)e.stopPropagation();};
          hit.onclick=e=>{if(routeMode)return;e.stopPropagation();Studio.selectNet(net.id);};
          air.append(line,hit);
        }
      }
    }
    $('pcb-summary').textContent=`${placed}/${project.components.length} footprints · ${links} unrouted · ${(project.pcb_routing?.routes||[]).length} routes · ${unmapped} net pins without pads · ${supplies} power nets${outside?' · '+outside+' footprints outside board':''}${outline.length?'':' · apply board size to set outline'}`;
    svg.setAttribute('viewBox',box.join(' '));
    probePathSummary();
  }
  async function exportBoard(mode){
    if(draft){$('pcb-error').textContent='Finish or cancel the route before exporting.';return;}
    if(drag||saving){$('pcb-error').textContent='Wait for the placement edit to finish.';return;}
    $('pcb-error').textContent='';$('pcb-export-status').textContent='Preparing '+mode+' ZIP…';
    $('pcb-export').disabled=$('pcb-export-review').disabled=true;
    try{const result=await Panels.exportBoard(mode);$('pcb-export-status').textContent=result?.cancelled?'Export cancelled.':result?.path?'Saved '+result.path:'Download started.';}
    catch(e){$('pcb-error').textContent=e.message;$('pcb-export-status').textContent='';}
    finally{$('pcb-export').disabled=$('pcb-export-review').disabled=false;}
  }
  function init(){
    $('pcb-routed-mode').onchange=async e=>{const wanted=e.target.checked;await edit('simulate-routed',{enabled:wanted});controls();};
    $('pcb-native-track').onchange=e=>{chosenRoute=e.target.value||null;controls();draw();};
    $('pcb-probe-clear').onclick=()=>{probe=null;probeReadout();draw();};
    $('pcb-probe-circuit').onclick=()=>{const nav=PCBProbe.navigation(probeBinding(),project);if(nav.net)Studio.revealProbe(nav.net,nav.gpio,'circuit');};
    $('pcb-probe-simulation').onclick=()=>{const nav=PCBProbe.navigation(probeBinding(),project);if(nav.gpio)Studio.revealProbe(nav.net,nav.gpio,'simulation');};
    $('simulation-probe-back').onclick=()=>Studio.showView('pcb');
    setInterval(()=>{if(probe)probeReadout();},250);
    $('pcb-import').onchange=async e=>{
      const files=[...e.target.files],board=files.find(f=>f.name.endsWith('.kicad_pcb')),pro=files.find(f=>f.name.endsWith('.kicad_pro'));
      if(!board){$('pcb-error').textContent='Choose a .kicad_pcb file, optionally with its .kicad_pro file.';return;}
      // The project update fits the imported board once its snapshot arrives.
      await edit('import-kicad',{board:await board.text(),project:pro?await pro.text():null});
      e.target.value='';
    };
    $('pcb-native-part').onchange=e=>{nativeRef=e.target.value;controls();draw();};
    $('pcb-native-place').onclick=()=>nativePlace([Number($('pcb-native-x').value),Number($('pcb-native-y').value)]);
    $('pcb-native-rotate').onclick=()=>{const c=project.views.pcb.native.design.components.find(c=>c.reference===nativeRef);if(c)nativePlace(c.placement.at.map(v=>v/1e6),((c.placement.rotation||0)+90000)%360000);};
    $('pcb-native-undo').onclick=()=>nativeAction('native-undo');
    $('pcb-native-redo').onclick=()=>nativeAction('native-redo');
    $('pcb-native-delete').onclick=async()=>{if(chosenRoute&&await nativeAction('native-edit',{command:{type:'delete_tracks',uuids:[chosenRoute]}})){chosenRoute=null;controls();draw();}};
    $('pcb-export').onclick=()=>exportBoard('fabrication');
    $('pcb-export-review').onclick=()=>exportBoard('review');
    $('pcb-route-mode').onclick=()=>{routeMode=!routeMode;draft=null;chosenRoute=null;routingControls();draw();};
    $('pcb-route-cancel').onclick=()=>{draft=null;routingControls();draw();};
    $('pcb-route-via').onclick=()=>{if(cursor)waypoint([snap(cursor.x),snap(cursor.y)],true);};
    $('pcb-route-delete').onclick=async()=>{if(chosenRoute&&await edit('delete-route',{route:chosenRoute})){chosenRoute=null;routingControls();draw();}};
    $('pcb-assign').onclick=()=>{if(selected)edit('assign',{component:selected,footprint:$('pcb-footprint').value||null});};
    $('pcb-rotate').onclick=()=>{const pcb=project.views.pcb;if(selected&&pcb.placements[selected])edit('place',{component:selected,at:pcb.placements[selected],rotation:((pcb.rotations[selected]||0)+90)%360});};
    $('pcb-size').onsubmit=e=>{e.preventDefault();edit('outline',{width:Number($('pcb-width').value),height:Number($('pcb-height').value)});};
    for(const input of document.querySelectorAll('#pcb-layer-controls input'))input.onchange=draw;
    $('pcb-fit').onclick=()=>{if(project?.views.pcb.native){nativeFit();draw();return;}const outline=project?.views.pcb.outline;const w=outline?.[1]?.[0]||50,h=outline?.[2]?.[1]||40;box=[-8,-8,w+16,h+16];draw();};
    const svg=$('pcb-svg');
    svg.onpointerdown=e=>{if(e.button!==0)return;if(routeMode){const p=point(e);waypoint([snap(p.x),snap(p.y)]);return;}svg.setPointerCapture(e.pointerId);drag={pan:true,start:{x:e.clientX,y:e.clientY},box:[...box]};};
    svg.onpointermove=e=>{
      cursor=point(e);if(draft){draw();return;}
      if(!drag)return;
      if(drag.pan){const rect=svg.getBoundingClientRect(),scale=Math.max(box[2]/rect.width,box[3]/rect.height);box=[drag.box[0]-(e.clientX-drag.start.x)*scale,drag.box[1]-(e.clientY-drag.start.y)*scale,box[2],box[3]];}
      else{const p=point(e);drag.at=[snap(drag.origin[0]+p.x-drag.start.x),snap(drag.origin[1]+p.y-drag.start.y)];drag.moved=Math.hypot(p.x-drag.start.x,p.y-drag.start.y)>.1;}
      draw();
    };
    svg.onpointerup=()=>{if(!drag)return;const d=drag;drag=null;
      if(d.nativeRef){nativeRef=d.nativeRef;if(d.moved)nativePlace(d.at);}
      else if(!d.pan){Studio.selectComponent(d.component);if(d.moved)edit('place',{component:d.component,at:d.at});}
      draw();};
    svg.onpointercancel=()=>{drag=null;draw();};
    svg.addEventListener('wheel',e=>{e.preventDefault();if(drag)return;const p=point(e),f=e.deltaY>0?1.12:1/1.12;if(box[2]*f<5||box[2]*f>2000)return;box=[p.x+(box[0]-p.x)*f,p.y+(box[1]-p.y)*f,box[2]*f,box[3]*f];draw();},{passive:false});
    document.addEventListener('keydown',e=>{if(document.body.dataset.designView!=='pcb'||e.target.closest('input,select,textarea'))return;if(project?.views.pcb.native){
      if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='z'){e.preventDefault();$(e.shiftKey?'pcb-native-redo':'pcb-native-undo').click();return;}
      if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='y'){e.preventDefault();$('pcb-native-redo').click();return;}
      if(e.key.toLowerCase()==='r'){e.preventDefault();$('pcb-native-rotate').click();return;}
      if(e.key==='Delete'||e.key==='Backspace'){e.preventDefault();$('pcb-native-delete').click();return;}
    }if(e.key==='Escape'){drag=null;draft=null;chosenRoute=null;routingControls();draw();}if(e.key.toLowerCase()==='v'&&draft){e.preventDefault();if(cursor)waypoint([snap(cursor.x),snap(cursor.y)],true);}if(e.key==='Backspace'&&draft){e.preventDefault();if(draft.points.length>1){draft.points.pop();draft.layer=draft.layers.pop();}else draft=null;routingControls();draw();}if((e.key==='Delete'||e.key==='Backspace')&&chosenRoute){e.preventDefault();$('pcb-route-delete').click();}if(e.key.toLowerCase()==='r'&&!routeMode)$('pcb-rotate').click();});
  }
  return {init,signal(message){if(!['workspace','benchstate','status','levels','pins','clickstate','reset','disconnected'].includes(message.type))return;probeModel.message(message);if($('pcb-probe-value'))probeReadout();},update(data,id){project=data;selected=id;const session=data.views.pcb.native?.session||data.id;if(probeSession!==session){probe=null;probeSession=session;}probeReadout();if(lastProject!==data.id){box=[-8,-8,66,56];lastProject=data.id;setupSeeded=false;draft=null;chosenRoute=null;}if(chosenRoute&&!(data.views.pcb.native?data.views.pcb.native.design.board.tracks.some(t=>t.uuid===chosenRoute):data.views.pcb.routes.some(r=>r.id===chosenRoute)))chosenRoute=null;if((data.views.pcb.native?.original_sha256||data.views.pcb.native?.sha256)!==nativeHash){nativeHash=data.views.pcb.native?.original_sha256||data.views.pcb.native?.sha256;if(nativeHash)nativeFit();}controls();if(!drag)draw();}};
})();
