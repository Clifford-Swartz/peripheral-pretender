// Shared electronics workspace. Copyright (c) 2026 Clifford Swartz. MIT License.
"use strict";
const Studio = (() => {
  let project = null, view = "simulation", chosen = null, drag = null;
  let box = [0, 0, 900, 520], signature = "";
  let wireStart = null, connection = null, busy = false, pinGesture = null;
  let pinLocations = {};
  const expanded = new Set();
  const pinSections = new Map();
  const $ = id => document.getElementById(id);
  const svgEl = (name, attrs = {}, text = null) => {
    const el = document.createElementNS("http://www.w3.org/2000/svg", name);
    for (const [key, value] of Object.entries(attrs)) el.setAttribute(key, value);
    if (text !== null) el.textContent = text;
    return el;
  };
  function update(req = {}) {
    if (!project) return;
    send({ type: "project-view", view, selected: chosen, ...req });
  }
  function setView(next, persist = true) {
    if (next !== view) { wireStart = null; connection = null; }
    view = next;
    document.body.dataset.designView = view;
    for (const button of document.querySelectorAll("#design-tabs button")) {
      button.setAttribute("aria-selected", String(button.dataset.view === view));
    }
    $("circuit-view").hidden = view !== "circuit";
    $("pcb-view").hidden = view !== "pcb";
    $("left").hidden = view !== "simulation";
    Panels.update();
    $("tl-toggle").hidden = view !== "simulation";
    if (view === "simulation" && !Panels.isDock) requestAnimationFrame(() => Bench.redraw());
    if (persist) update();
  }
  function selectComponent(id, persist = true) {
    chosen = id;
    const c = project?.components.find(c => c.id === id);
    if (c?.source.startsWith("twin:")) {
      const key = c.source.slice(5);
      if (twins[key] && selected !== key) {
        selected = key;
        for (const tv of Object.values(twins)) tv.label();
        renderSide(); Workspace.selected(); Timeline.selected();
      }
    }
    if (typeof Bench !== "undefined") Bench.selectPart(c?.source.startsWith("part:") ? c.source.slice(5) : null);
    render();
    if (persist) update();
  }
  function render() {
    if (!project) return;
    $("project-name").textContent = project.name;
    const list = $("project-components"); list.replaceChildren();
    for (const c of project.components) {
      const button = document.createElement("button");
      button.type = "button"; button.className = "project-component";
      button.setAttribute("aria-pressed", String(c.id === chosen));
      const ref = document.createElement("b"); ref.textContent = c.ref;
      const label = document.createElement("span"); label.textContent = c.name;
      button.append(ref, label); button.title = c.name;
      button.onclick = () => selectComponent(c.id);
      list.append(button);
    }
    $("project-summary").textContent = `${project.components.length} components · ${project.nets.length} nets`;
    $("pcb-component-count").textContent = `${project.components.length} components and ${project.nets.length} nets share this project. No footprints have been assigned yet.`;
    const layers = $("pcb-layers"); layers.replaceChildren();
    for (const layer of project.views.pcb.layers) {
      const badge = document.createElement("span"); badge.textContent = layer;
      layers.append(badge);
    }
    if (connection && !project.connections?.some(w=>w.id===connection)) connection=null;
    const known=new Set([...project.components.flatMap(c=>c.pins.map(p=>p.id)),...(project.power_ports||[]).map(p=>p.id)]);
    if(wireStart&&!known.has(wireStart))wireStart=null;
    renderInspector();
    if (!Panels.isDock) renderCircuit();
    renderTools();
    Panels.selection(project.components.find(c=>c.id===chosen));
  }
  function renderInspector() {
    const panel = $("component-details"); panel.replaceChildren();
    const c = project.components.find(c => c.id === chosen);
    if (!c) {
      panel.textContent = "Select a component to inspect its package and connections.";
      return;
    }
    const title = document.createElement("h3"); title.textContent = c.name;
    const subtitle = document.createElement("p"); subtitle.className = "project-muted";
    subtitle.textContent = `${c.ref} · ${c.kind === "assembly" ? "Reusable assembly" : c.kind === "mcu" ? "Bare MCU" : "Circuit part"}`;
    panel.append(title, subtitle);
    const dl = document.createElement("dl");
    const field = (name, value) => {
      const dt = document.createElement("dt"), dd = document.createElement("dd");
      dt.textContent = name; dd.textContent = String(value); dl.append(dt, dd);
    };
    field("Package", c.package?.name || "Not assigned");
    field("PCB footprint", c.footprint || "Not assigned");
    field("Pins / terminals", c.pins.length);
    for (const [name, value] of Object.entries(c.properties)) {
      if (name === "chip_setup") continue;
      field(name.replaceAll("_", " "), name === "firmware" && value ? String(value).split(/[\\/]/).pop() : value || "Not loaded");
    }
    panel.append(dl);
    const pinSection=document.createElement("details");pinSection.className="tool-section";
    pinSection.open=!!wireStart||(pinSections.get(c.id)??view==="circuit");
    const nets=document.createElement("summary");nets.textContent="Pins and connections";pinSection.append(nets);
    pinSection.ontoggle=()=>pinSections.set(c.id,pinSection.open);
    const pinBody=document.createElement("div");pinBody.className="tool-section-body";pinSection.append(pinBody);panel.append(pinSection);
    if(c.kind!=="part"){
      const expand=document.createElement("button");
      expand.textContent=expanded.has(c.id)?"Collapse unused pins":"Show all symbol pins";
      expand.onclick=()=>{
        expanded.has(c.id)?expanded.delete(c.id):expanded.add(c.id);
        Panels.expand(c.id,expanded.has(c.id));render();$("circuit-fit").click();
      };
      pinBody.append(expand);
    }
    const filter=document.createElement("input");filter.type="search";
    filter.placeholder="Find pin by name or number";filter.setAttribute("aria-label","Find pin by name or number");
    const rows=document.createElement("div");rows.className="project-pin-list";
    for (const pin of c.pins) {
      const net = project.nets.find(n => n.pins.includes(pin.id));
      const row = document.createElement("button"); row.type="button";row.className = "project-pin";
      row.setAttribute("aria-label",`Connect ${c.ref} pin ${pin.number} ${pin.name}`);
      row.dataset.search=`${pin.number} ${pin.name}`.toLowerCase();
      row.disabled=pin.connectable===false||busy;
      row.setAttribute("aria-pressed",String(wireStart===pin.id));
      const p = document.createElement("span"); p.textContent = `${pin.number} · ${pin.name}`;
      const n = document.createElement("span"); n.textContent = net?.name || (pin.connectable===false?"NC":"Open");
      row.onclick=()=>wirePin(pin.id);
      row.append(p, n); rows.append(row);
    }
    filter.oninput=()=>{for(const row of rows.children)row.hidden=!row.dataset.search.includes(filter.value.toLowerCase());};
    pinBody.append(filter,rows);
    const note = document.createElement("p"); note.className = "project-muted";
    note.textContent = "Shared selection across Circuit, PCB, and Simulation."; panel.append(note);
    if (c.source.startsWith("twin:")) {
      const run = document.createElement("button"); run.textContent = "Open in Simulation";
      run.onclick = () => setView("simulation"); panel.append(run);
    }
  }
  function pinName(id) {
    const port=project.power_ports?.find(p=>p.id===id);if(port)return port.name;
    for(const c of project.components){const p=c.pins.find(p=>p.id===id);if(p)return `${c.ref} · ${p.number} ${p.name}`;}
    return "pin";
  }
  async function editCircuit(action, args={}) {
    if(busy)return;
    busy=true;$("circuit-error").textContent="";renderTools();
    try{
      await Panels.request({type:"circuit-edit",action,...args});
      wireStart=null;connection=null;
    }catch(e){$("circuit-error").textContent=e.message;}
    finally{busy=false;render();}
  }
  function wirePin(id) {
    if(busy)return;
    connection=null;$("circuit-error").textContent="";
    if(wireStart===id){wireStart=null;render();return;}
    if(wireStart)editCircuit("connect",{a:wireStart,b:id});
    else{wireStart=id;render();}
  }
  function renderTools() {
    const ports=$("circuit-power");ports.replaceChildren();
    for(const p of project.power_ports||[]){
      const b=document.createElement("button");b.type="button";b.textContent=p.name==="3V3"?"VDD (3V3)":p.name==="5V"?"+5 V":"GND";
      b.setAttribute("aria-label",`Connect power ${p.name}`);b.setAttribute("aria-pressed",String(wireStart===p.id));
      b.disabled=busy;b.onclick=()=>wirePin(p.id);ports.append(b);
    }
    $("circuit-undo").disabled=busy||!project.circuit_edit?.undo;
    $("circuit-redo").disabled=busy||!project.circuit_edit?.redo;
    $("circuit-delete").disabled=busy||!connection;
    $("circuit-cancel").hidden=!wireStart;
    $("circuit-instruction").textContent=busy?"Updating circuit…":wireStart?`From ${pinName(wireStart)} · choose a second pin, or Escape to cancel`:connection?"Wire selected · Remove wire or Delete to disconnect":"Click two pin circles or drag between them to connect · Escape cancels";
    Panels.wireState(wireStart,connection);
  }
  function renderCircuit() {
    if (drag) return;
    const svg = $("circuit-svg"); svg.replaceChildren();
    $("circuit-empty").hidden = !!project.components.length;
    const locations = {}, directions = {}, obstacles = [], wirePaths = [], shapes = [], wires = svgEl("g", {class:"project-nets"});
    svg.append(wires);
    let right = 600, bottom = 360, left=-40, top=-120;
    const terminal=(group,pin,x,y)=>{
      const target=svgEl("g",{role:"button",tabindex:pin.connectable===false?-1:0,"aria-label":`Connect ${pinName(pin.id)}`,class:`schematic-pin${wireStart===pin.id?" armed":""}${pin.connectable===false?" unavailable":""}`,"data-pin":pin.id});
      target.append(svgEl("circle",{cx:x,cy:y,r:15,class:"pin-hit"}),svgEl("circle",{cx:x,cy:y,r:4,class:"pin-dot"}),svgEl("title",{},pinName(pin.id)));
      target.addEventListener("pointerdown",e=>{
        e.stopPropagation();if(e.button!==0||pin.connectable===false||busy)return;
        e.preventDefault();svg.setPointerCapture(e.pointerId);
        pinGesture={id:pin.id,x:e.clientX,y:e.clientY};
      });
      target.addEventListener("keydown",e=>{
        if((e.key==="Enter"||e.key===" ")&&pin.connectable!==false){e.preventDefault();wirePin(pin.id);}
      });
      group.append(target);
    };
    (project.power_ports||[]).forEach((port,i)=>{
      const x=80+i*200,y=-40;
      const g=svgEl("g",{transform:`translate(${x} ${y})`});g.append(Schematic.power(port));
      terminal(g,port,0,0);shapes.push(g);locations[port.id]=[x,y];
      directions[port.id]=port.name==="GND"?[0,-1]:[0,1];
    });
    for (const c of project.components) {
      const at = project.views.circuit.placements[c.id] || [80,80];
      const annotated={...c,pins:c.pins.map(p=>({...p,used:p.id===wireStart||project.nets.some(n=>n.pins.includes(p.id))}))};
      const geometry=Schematic.symbol(annotated,expanded.has(c.id));
      const {width,height}=geometry;
      const [x,y] = at;
      const obstacleIndex=obstacles.length;
      obstacles.push(c.kind==="part"?[x+40,y+32,x+width-40,y+100]:[x+20,y+35,x+width-20,y+height-30]);
      right = Math.max(right, x+width+90); bottom = Math.max(bottom, y+height+60);
      left=Math.min(left,x-60);top=Math.min(top,y-60);
      const g = svgEl("g", {class:`project-symbol${c.id === chosen ? " selected" : ""}`, "data-component":c.id,transform:`translate(${x} ${y})`});
      g.append(geometry.g);
      geometry.pins.forEach(pin=>{
        terminal(g,pin,pin.x,pin.y);locations[pin.id]=[x+pin.x,y+pin.y];
        directions[pin.id]=pin.x<=20?[-1,0]:pin.x>=width-20?[1,0]:pin.y<=30?[0,-1]:[0,1];
      });
      g.addEventListener("pointerdown", e => {
        if(e.button!==0)return;
        e.preventDefault();
        svg.setPointerCapture(e.pointerId);
        const p=point(e), obstacle=[...obstacles[obstacleIndex]];
        wireStart=null;connection=null;$("wire-preview")?.setAttribute("hidden","");
        drag={id:c.id,start:p,at:[...at],group:g,moved:false,pointer:e.pointerId,
          reroute(position){
            const dx=position[0]-at[0],dy=position[1]-at[1];
            geometry.pins.forEach(pin=>{locations[pin.id]=[position[0]+pin.x,position[1]+pin.y];});
            obstacles[obstacleIndex]=[obstacle[0]+dx,obstacle[1]+dy,obstacle[2]+dx,obstacle[3]+dy];
            for(const {wire,ink,hit} of wirePaths){
              const d=Schematic.route(locations[wire.a],locations[wire.b],directions[wire.a],directions[wire.b],obstacles);
              ink.setAttribute("d",d);hit.setAttribute("d",d);
            }
          }};
        svg.classList.add("moving-component");
      });
      shapes.push(g);
    }
    // Draw explicit editable wire edges, never a fictitious tree for a net.
    for (const w of project.connections||[]) {
      const a=locations[w.a],b=locations[w.b];if(!a||!b)continue;
      const d=Schematic.route(a,b,directions[w.a],directions[w.b],obstacles);
      const g=svgEl("g",{class:`circuit-wire${connection===w.id?" selected":""}`,"data-connection":w.id});
      const ink=svgEl("path",{d,class:"wire-ink"}),hit=svgEl("path",{d,class:"wire-hit"});
      g.append(ink,hit,svgEl("title",{},`${pinName(w.a)} → ${pinName(w.b)}`));
      wirePaths.push({wire:w,ink,hit});
      g.addEventListener("click",e=>{e.stopPropagation();wireStart=null;connection=w.id;render();});
      wires.append(g);
    }
    svg.append(...shapes);
    pinLocations=locations;
    svg.append(svgEl("path",{id:"wire-preview",class:"wire-preview",hidden:""}));
    const nextSignature=project.components.map(c=>c.id).join();
    const bounds=[left,top,right-left,bottom-top];
    if(nextSignature!==signature){box=bounds; signature=nextSignature;}
    svg.dataset.bounds=JSON.stringify(bounds);
    svg.setAttribute("viewBox",box.join(" "));
  }
  function point(e) {
    const p=$('circuit-svg').createSVGPoint(); p.x=e.clientX;p.y=e.clientY;
    return p.matrixTransform($('circuit-svg').getScreenCTM().inverse());
  }
  function addOnBench() {
    setView("simulation");
    document.body.classList.remove("palette-closed");
    $("pal-q").focus();
  }
  function init() {
    document.body.dataset.designView=view;
    document.querySelectorAll("#design-tabs button").forEach(b=>b.onclick=()=>setView(b.dataset.view));
    $("add-on-bench").onclick=addOnBench; $("circuit-add").onclick=addOnBench;
    $("pcb-back").onclick=()=>setView("circuit");
    $("palette-toggle").addEventListener("click",()=>{if(view!=="simulation"){setView("simulation");document.body.classList.remove("palette-closed");}});
    $("circuit-undo").onclick=()=>editCircuit("undo");$("circuit-redo").onclick=()=>editCircuit("redo");
    $("circuit-delete").onclick=()=>{if(connection)editCircuit("disconnect",{connection});};
    $("circuit-cancel").onclick=()=>{wireStart=null;render();};
    const svg=$("circuit-svg");
    svg.addEventListener("pointermove",e=>{
      const start=pinLocations[pinGesture?.id||wireStart],preview=$("wire-preview");
      if(start&&preview){const p=point(e);preview.removeAttribute("hidden");
        preview.setAttribute("d",`M${start[0]} ${start[1]} H${p.x} V${p.y}`);}
      if(!drag)return;
      const p=point(e), x=drag.at[0]+p.x-drag.start.x, y=drag.at[1]+p.y-drag.start.y;
      if(Math.hypot(p.x-drag.start.x,p.y-drag.start.y)>3)drag.moved=true;
      drag.position=[Math.round(x),Math.round(y)];
      drag.group.setAttribute("transform",`translate(${drag.position[0]} ${drag.position[1]})`);
      drag.reroute(drag.position);
    });
    svg.addEventListener("pointerup",e=>{
      if(pinGesture){
        const gesture=pinGesture;pinGesture=null;
        const target=document.elementFromPoint(e.clientX,e.clientY)?.closest("[data-pin]");
        const end=target&&!target.classList.contains("unavailable")?target.dataset.pin:null;
        if(end&&end!==gesture.id&&Math.hypot(e.clientX-gesture.x,e.clientY-gesture.y)>4){
          wireStart=gesture.id;wirePin(end);
        }else wirePin(gesture.id);
        return;
      }
      if(!drag)return;
      const d=drag;drag=null;chosen=d.id;svg.classList.remove("moving-component");
      if(d.moved){project.views.circuit.placements[d.id]=d.position;update({at:d.position});}
      else selectComponent(d.id);
      render();
    });
    svg.addEventListener("pointercancel",()=>{drag=null;pinGesture=null;svg.classList.remove("moving-component");render();});
    svg.addEventListener("pointerleave",()=>{$("wire-preview")?.setAttribute("hidden","");});
    document.addEventListener("keydown",e=>{
      if(view!=="circuit"||e.target.closest("input,textarea,select"))return;
      if(e.key==="Escape"){drag=null;pinGesture=null;svg.classList.remove("moving-component");wireStart=null;connection=null;render();}
      if((e.key==="Delete"||e.key==="Backspace")&&connection){e.preventDefault();editCircuit("disconnect",{connection});}
      if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==="z"){
        e.preventDefault();editCircuit(e.shiftKey?"redo":"undo");
      }
    });
    svg.addEventListener("wheel",e=>{
      e.preventDefault();const p=point(e),factor=e.deltaY>0?1.12:1/1.12;
      if(box[2]*factor<150||box[2]*factor>10000)return;
      box=[p.x+(box[0]-p.x)*factor,p.y+(box[1]-p.y)*factor,box[2]*factor,box[3]*factor];
      svg.setAttribute("viewBox",box.join(" "));
    },{passive:false});
    $("circuit-fit").onclick=()=>{box=JSON.parse(svg.dataset.bounds||"[0,0,900,520]");svg.setAttribute("viewBox",box.join(" "));};
    setView(view,false);
  }
  return {init, project(data) {
    if(!data)return;
    if(workspaceMsg)workspaceMsg.project=data;
    project=data; chosen=data.ui.selected;
    setView(data.ui.view,false);selectComponent(chosen,false);
  }, selectTwin(key){
    const c=project?.components.find(c=>c.source==="twin:"+key);
    if(c)selectComponent(c.id);
  }, selectPart(id){
    const c=project?.components.find(c=>c.source==="part:"+id);
    if(c&&chosen!==c.id)selectComponent(c.id);
  }, wireState(state){
    wireStart=typeof state.start==="string"?state.start:null;
    connection=typeof state.connection==="string"?state.connection:null;
    render();
  }, expand(id,show){
    if(show)expanded.add(id);else expanded.delete(id);
    render();if(!Panels.isDock)$("circuit-fit").click();
  }};
})();
