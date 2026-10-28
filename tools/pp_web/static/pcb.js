// PCB placement shares circuit pin identities; coordinates are millimetres.
'use strict';
const PCB=(()=>{
  const $=id=>document.getElementById(id);
  let project=null,selected=null,drag=null,box=[-8,-8,66,56],lastProject=null;
  const el=(name,attrs={},text)=>{const e=document.createElementNS('http://www.w3.org/2000/svg',name);for(const [k,v] of Object.entries(attrs))e.setAttribute(k,v);if(text!==undefined)e.textContent=text;return e;};
  const visible=id=>$(id).checked;
  const snap=n=>Math.round(n/Number($('pcb-grid').value))*Number($('pcb-grid').value);
  const transform=(p,at,rotation)=>{const a=rotation*Math.PI/180;return [at[0]+p[0]*Math.cos(a)-p[1]*Math.sin(a),at[1]+p[0]*Math.sin(a)+p[1]*Math.cos(a)];};
  function point(e){const p=$('pcb-svg').createSVGPoint();p.x=e.clientX;p.y=e.clientY;return p.matrixTransform($('pcb-svg').getScreenCTM().inverse());}
  async function edit(action,args={}){
    $('pcb-error').textContent='';
    try{await Panels.request({type:'pcb-edit',action,...args});}
    catch(e){$('pcb-error').textContent=e.message;draw();}
  }
  function controls(){
    const c=project.components.find(c=>c.id===selected),options=$('pcb-footprint');options.replaceChildren();
    const empty=document.createElement('option');empty.value='';empty.textContent='Unassigned';options.append(empty);
    for(const id of project.pcb_options[c?.id]||[]){const o=document.createElement('option');o.value=id;o.textContent=id;options.append(o);}
    options.value=project.views.pcb.assignments[c?.id]||'';
    $('pcb-selected').textContent=c?`${c.ref} · ${c.name}`:'Choose a component';
    $('pcb-assign').disabled=!c;$('pcb-rotate').disabled=!c||!c.footprint;
    $('pcb-footprint').disabled=!c;
    const tray=$('pcb-unassigned');tray.replaceChildren();
    for(const component of project.components.filter(c=>!c.footprint)){
      const button=document.createElement('button');button.textContent=component.ref+' · '+component.name;
      button.onclick=()=>Studio.selectComponent(component.id);tray.append(button);
    }
    $('pcb-assignment-note').textContent=!c?'Select a component to assign its land pattern.':
      (project.pcb_options[c.id]||[]).length?'Choose the physical package you will fit.':
      'No matching footprint bundled for this component yet.';
    const outline=project.views.pcb.outline;
    if(outline.length&&!['pcb-width','pcb-height'].includes(document.activeElement?.id)){
      $('pcb-width').value=outline[1][0];$('pcb-height').value=outline[2][1];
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
    const air=el('g',{class:'pcb-airwires'}),parts=el('g');svg.append(air,parts);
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
          const rect=el('rect',{x:pad.x-pad.width/2,y:pad.y-pad.height/2,width:pad.width,height:pad.height,rx:pad.shape==='roundrect'?.08:0,class:'pcb-pad'});
          const net=project.nets.find(n=>n.pins.includes(pin));
          rect.append(el('title',{},`${c.ref} pad ${pad.number} · ${net?.name||'unconnected'}`));group.append(rect);
        }
      }
      if(offboard)outside++;
      if(visible('pcb-layer-silk')){
        for(const line of fp.silk)group.append(el('line',{x1:line[0],y1:line[1],x2:line[2],y2:line[3],class:'pcb-silk'}));
        group.append(el('text',{x:fp.reference[0],y:fp.reference[1],class:'pcb-reference','text-anchor':'middle'},c.ref));
      }
      group.addEventListener('pointerdown',e=>{
        if(e.button!==0)return;e.stopPropagation();e.preventDefault();svg.setPointerCapture(e.pointerId);
        const p=point(e);drag={component:c.id,start:p,origin:[...saved],at:[...saved],moved:false};
      });parts.append(group);
    }
    // Minimum spanning tree of each net, recalculated during placement.
    let links=0,unmapped=0;
    const supplies=project.nets.filter(n=>n.rails.length).length;
    for(const net of project.nets){
      const pads=net.pins.map(id=>locations.get(id)).filter(Boolean);
      unmapped+=net.pins.filter(id=>!locations.has(id)).length;
      if(pads.length<2)continue;
      const connected=[pads.shift()];
      while(pads.length){
        let best=null;
        for(const a of connected)for(let i=0;i<pads.length;i++){
          const b=pads[i],distance=Math.hypot(a[0]-b[0],a[1]-b[1]);
          if(!best||distance<best.distance)best={a,b,i,distance};
        }
        if(visible('pcb-layer-air')){const line=el('line',{x1:best.a[0],y1:best.a[1],x2:best.b[0],y2:best.b[1]});line.append(el('title',{},net.name));air.append(line);}
        links++;connected.push(pads.splice(best.i,1)[0]);
      }
    }
    $('pcb-summary').textContent=`${placed}/${project.components.length} footprints · ${links} airwires · ${unmapped} net pins without pads · ${supplies} power nets${outside?' · '+outside+' footprints outside board':''}${outline.length?'':' · apply board size to set outline'}`;
    svg.setAttribute('viewBox',box.join(' '));
  }
  function init(){
    $('pcb-assign').onclick=()=>{if(selected)edit('assign',{component:selected,footprint:$('pcb-footprint').value||null});};
    $('pcb-rotate').onclick=()=>{const pcb=project.views.pcb;if(selected&&pcb.placements[selected])edit('place',{component:selected,at:pcb.placements[selected],rotation:((pcb.rotations[selected]||0)+90)%360});};
    $('pcb-size').onsubmit=e=>{e.preventDefault();edit('outline',{width:Number($('pcb-width').value),height:Number($('pcb-height').value)});};
    for(const input of document.querySelectorAll('#pcb-layer-controls input'))input.onchange=draw;
    $('pcb-fit').onclick=()=>{const outline=project?.views.pcb.outline;const w=outline?.[1]?.[0]||50,h=outline?.[2]?.[1]||40;box=[-8,-8,w+16,h+16];draw();};
    const svg=$('pcb-svg');
    svg.onpointerdown=e=>{if(e.button!==0)return;svg.setPointerCapture(e.pointerId);drag={pan:true,start:{x:e.clientX,y:e.clientY},box:[...box]};};
    svg.onpointermove=e=>{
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
    document.addEventListener('keydown',e=>{if(document.body.dataset.designView!=='pcb'||e.target.closest('input,select,textarea'))return;if(e.key==='Escape'){drag=null;draw();}if(e.key.toLowerCase()==='r')$('pcb-rotate').click();});
  }
  return {init,update(data,id){project=data;selected=id;if(lastProject!==data.id){box=[-8,-8,66,56];lastProject=data.id;}controls();if(!drag)draw();}};
})();
