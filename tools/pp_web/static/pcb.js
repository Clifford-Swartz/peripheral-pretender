// PCB placement shares circuit pin identities; coordinates are millimetres.
'use strict';
const PCB=(()=>{
  const $=id=>document.getElementById(id);
  let project=null,selected=null,drag=null,box=[-8,-8,66,56],lastProject=null,routeMode=false,draft=null,cursor=null,chosenRoute=null,saving=false,setupSeeded=false;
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
  function draw(){
    if(!project||Panels.isDock)return;
    const svg=$('pcb-svg');svg.replaceChildren();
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
        line.onpointerdown=e=>{e.stopPropagation();};
        line.onclick=e=>{e.stopPropagation();if(routeMode)return;chosenRoute=route.id;routingControls();draw();if(route.net)Studio.selectNet(route.net);};
        const hit=el('line',{x1:a[0],y1:a[1],x2:b[0],y2:b[1],class:'pcb-track-hit','stroke-width':Math.max(route.width,.8),'data-pcb-route':route.id});
        hit.onpointerdown=e=>e.stopPropagation();hit.onclick=line.onclick;
        copper.append(line,hit);
      }
      if(visible('pcb-layer-copper')||visible('pcb-layer-bottom'))for(let i=1;i<points.length-1;i++){
        if(route.layers[i-1]===route.layers[i])continue;const p=points[i];
        const via=el('circle',{cx:p[0],cy:p[1],r:route.via_diameter/2,class:'pcb-via'});via.append(el('title',{},`Via ${route.via_diameter} / ${route.via_drill} mm`));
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
    $('pcb-fit').onclick=()=>{const outline=project?.views.pcb.outline;const w=outline?.[1]?.[0]||50,h=outline?.[2]?.[1]||40;box=[-8,-8,w+16,h+16];draw();};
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
      if(!d.pan){Studio.selectComponent(d.component);if(d.moved)edit('place',{component:d.component,at:d.at});}
      draw();};
    svg.onpointercancel=()=>{drag=null;draw();};
    svg.addEventListener('wheel',e=>{e.preventDefault();if(drag)return;const p=point(e),f=e.deltaY>0?1.12:1/1.12;if(box[2]*f<5||box[2]*f>2000)return;box=[p.x+(box[0]-p.x)*f,p.y+(box[1]-p.y)*f,box[2]*f,box[3]*f];draw();},{passive:false});
    document.addEventListener('keydown',e=>{if(document.body.dataset.designView!=='pcb'||e.target.closest('input,select,textarea'))return;if(e.key==='Escape'){drag=null;draft=null;chosenRoute=null;routingControls();draw();}if(e.key.toLowerCase()==='v'&&draft){e.preventDefault();if(cursor)waypoint([snap(cursor.x),snap(cursor.y)],true);}if(e.key==='Backspace'&&draft){e.preventDefault();if(draft.points.length>1){draft.points.pop();draft.layer=draft.layers.pop();}else draft=null;routingControls();draw();}if((e.key==='Delete'||e.key==='Backspace')&&chosenRoute){e.preventDefault();$('pcb-route-delete').click();}if(e.key.toLowerCase()==='r'&&!routeMode)$('pcb-rotate').click();});
  }
  return {init,update(data,id){project=data;selected=id;if(lastProject!==data.id){box=[-8,-8,66,56];lastProject=data.id;setupSeeded=false;draft=null;chosenRoute=null;}if(chosenRoute&&!data.views.pcb.routes.some(r=>r.id===chosenRoute))chosenRoute=null;controls();if(!drag)draw();}};
})();
