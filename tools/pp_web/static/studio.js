// Shared electronics workspace. Copyright (c) 2026 Clifford Swartz. MIT License.
"use strict";
const Studio = (() => {
  let project = null, view = "simulation", chosen = null, drag = null;
  let box = [0, 0, 900, 520], signature = "";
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
    view = next;
    document.body.dataset.designView = view;
    for (const button of document.querySelectorAll("#design-tabs button")) {
      button.setAttribute("aria-selected", String(button.dataset.view === view));
    }
    $("circuit-view").hidden = view !== "circuit";
    $("pcb-view").hidden = view !== "pcb";
    $("left").hidden = view !== "simulation";
    $("side").hidden = view !== "simulation";
    $("project-inspector").hidden = view === "simulation";
    $("tl-toggle").hidden = view !== "simulation";
    if (view === "simulation") requestAnimationFrame(() => Bench.redraw());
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
    renderInspector(); renderCircuit();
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
    const nets = document.createElement("h3"); nets.textContent = "Connected nets"; panel.append(nets);
    let connected = 0;
    for (const pin of c.pins) {
      const net = project.nets.find(n => n.pins.includes(pin.id));
      if (!net) continue;
      connected++;
      const row = document.createElement("div"); row.className = "project-pin";
      const p = document.createElement("span"); p.textContent = `${pin.number} · ${pin.name}`;
      const n = document.createElement("span"); n.textContent = net.name;
      row.append(p, n); panel.append(row);
    }
    if (!connected) { const p = document.createElement("p"); p.textContent = "No connected pins yet."; panel.append(p); }
    const note = document.createElement("p"); note.className = "project-muted";
    note.textContent = "Shared selection across Circuit, PCB, and Simulation."; panel.append(note);
    if (c.source.startsWith("twin:")) {
      const run = document.createElement("button"); run.textContent = "Open in Simulation";
      run.onclick = () => setView("simulation"); panel.append(run);
    }
  }
  function renderCircuit() {
    if (drag) return;
    const svg = $("circuit-svg"); svg.replaceChildren();
    $("circuit-empty").hidden = !!project.components.length;
    const locations = {}, shapes = [], wires = svgEl("g", {class:"project-nets"});
    svg.append(wires);
    let right = 600, bottom = 360;
    for (const c of project.components) {
      const at = project.views.circuit.placements[c.id] || [80,80];
      const connected = c.pins.filter(p => project.nets.some(n => n.pins.includes(p.id)));
      const displayed = connected.slice(0, c.id === chosen ? 64 : 12);
      const height = Math.max(100, 68 + Math.ceil(displayed.length / 2)*25);
      const [x,y] = at, width = 190;
      right = Math.max(right, x+width+90); bottom = Math.max(bottom, y+height+60);
      const g = svgEl("g", {class:`project-symbol${c.id === chosen ? " selected" : ""}`, "data-component":c.id,transform:`translate(${x} ${y})`});
      g.append(svgEl("rect",{width,height,rx:3}));
      g.append(svgEl("text",{x:12,y:23,class:"project-ref"},c.ref));
      const label = c.properties.device?.toUpperCase() || c.name;
      const t = svgEl("text",{x:12,y:45},label.length > 24 ? label.slice(0,22)+"…" : label);
      t.append(svgEl("title",{},label)); g.append(t);
      if (!displayed.length) g.append(svgEl("text",{x:12,y:75,class:"project-symbol-note"},`${c.pins.length} pins · no connections`));
      displayed.forEach((pin,i) => {
        const side = i%2, cy=70+Math.floor(i/2)*25;
        const x1 = side ? width : 0, x2=side ? width+18 : -18;
        g.append(svgEl("line",{x1,y1:cy,x2,y2:cy}));
        const name = pin.name.length>13 ? pin.name.slice(0,11)+"…" : pin.name;
        const text = svgEl("text",{x:side?width-8:8,y:cy-6,"text-anchor":side?"end":"start",class:"project-pin-label"},name);
        text.append(svgEl("title",{},`${pin.number} · ${pin.name}`)); g.append(text);
        locations[pin.id]=[x+x2,y+cy];
      });
      if (connected.length>displayed.length) g.append(svgEl("text",{x:12,y:height-8,class:"project-symbol-note"},`+${connected.length-displayed.length} connected pins`));
      g.addEventListener("pointerdown", e => {
        if(e.button!==0)return;
        e.preventDefault();
        svg.setPointerCapture(e.pointerId);
        const p=point(e); drag={id:c.id,start:p,at:[...at],group:g,moved:false,pointer:e.pointerId};
      });
      shapes.push(g);
    }
    for (const net of project.nets) {
      const ends=net.pins.map(id=>locations[id]).filter(Boolean);
      if(!ends.length)continue;
      const [a,b]=ends[0];
      for (const [x,y] of ends.slice(1)) {
        const mid=(a+x)/2;
        const path=svgEl("path",{d:`M${a} ${b} H${mid} V${y} H${x}`});
        path.append(svgEl("title",{},net.name)); wires.append(path);
      }
      wires.append(svgEl("text",{x:a+4,y:b+15},net.name));
    }
    svg.append(...shapes);
    const nextSignature=project.components.map(c=>c.id).join();
    if(nextSignature!==signature){box=[0,0,right,bottom]; signature=nextSignature;}
    svg.dataset.bounds=JSON.stringify([0,0,right,bottom]);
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
    $("palette-toggle").addEventListener("click",()=>{if(view!=="simulation")setView("simulation");});
    const svg=$("circuit-svg");
    svg.addEventListener("pointermove",e=>{
      if(!drag)return;
      const p=point(e), x=drag.at[0]+p.x-drag.start.x, y=drag.at[1]+p.y-drag.start.y;
      if(Math.hypot(p.x-drag.start.x,p.y-drag.start.y)>3)drag.moved=true;
      drag.position=[Math.round(x),Math.round(y)];
      drag.group.setAttribute("transform",`translate(${x} ${y})`);
    });
    svg.addEventListener("pointerup",()=>{
      if(!drag)return;
      const d=drag;drag=null;chosen=d.id;
      if(d.moved){project.views.circuit.placements[d.id]=d.position;update({at:d.position});}
      else selectComponent(d.id);
      render();
    });
    svg.addEventListener("pointercancel",()=>{drag=null;render();});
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
    project=data; chosen=data.ui.selected;
    setView(data.ui.view,false);selectComponent(chosen,false);
  }, selectTwin(key){
    const c=project?.components.find(c=>c.source==="twin:"+key);
    if(c)selectComponent(c.id);
  }, selectPart(id){
    const c=project?.components.find(c=>c.source==="part:"+id);
    if(c&&chosen!==c.id)selectComponent(c.id);
  }};
})();
