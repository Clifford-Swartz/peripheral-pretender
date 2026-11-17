// Shared electronics workspace. Copyright (c) 2026 Clifford Swartz. MIT License.
"use strict";
const Studio = (() => {
  let project = null, view = Panels.designView || "simulation", chosen = null, drag = null;
  let box = [0, 0, 900, 520], signature = "";
  let wireStart = null, connection = null, busy = false, pinGesture = null;
  let pinLocations = {};
  const signalModel = new PCBProbe.Model(), signalHistory = new PCBProbe.History();
  let signalBinding = null, signalKey = '', signalValue = null, signalChart = null, signalCaption = null;
  let inspectedSelection;
  // Circuit draws every pin of a symbol; the ones asked to hide their
  // unused pins are in the project's view state (views.circuit.hide_unused)
  const hidesUnused = id => (project?.views.circuit.hide_unused || []).includes(id);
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
    if(Panels.designView){
      if(persist&&next!==Panels.designView){Panels.openDesign(next);return;}
      next=Panels.designView;
    }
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
  // The shared selection: a component or a net, the same in every view.
  const chosenNet = () => project?.nets.find(n => n.id === chosen) || null;
  const netOf = pin => project.nets.find(n => n.pins.includes(pin)) ||
    project.nets.find(n => n.rails.includes(project.power_ports?.find(p => p.id === pin)?.name)) || null;
  function netEnds() {
    const net = chosenNet();
    if (!net) return null;
    const ends = new Set(net.rails.map(r => "rail:" + r));
    for (const c of project.components) for (const p of c.pins) {
      if (net.pins.includes(p.id)) for (const e of p.endpoints) ends.add(e);
    }
    return ends;
  }
  // Simulation's side of it: the board, the Click on its socket, the part
  // or the wires of the net
  function markSimulation(c) {
    if (typeof Bench !== "undefined") {
      Bench.selectPart(c?.source.startsWith("part:") ? c.source.slice(5) : null);
      Bench.selectNet(netEnds());
    }
    for (const art of document.querySelectorAll(".click-board[data-plugged]")) {
      art.classList.toggle("selected", !!c && c.source === "slot:" + art.dataset.plugged);
    }
  }
  function selectComponent(id, persist = true) {
    chosen = id;
    const c = project?.components.find(c => c.id === id);
    const key = c?.source.startsWith("twin:") ? c.source.slice(5)
      : c?.source.startsWith("slot:") ? c.source.slice(5).split("/")[0] : null;
    if (key && twins[key] && selected !== key) {
      selected = key;
      for (const tv of Object.values(twins)) tv.label();
      renderSide(); Workspace.selected(); Timeline.selected();
    }
    markSimulation(c);
    render();
    if (persist) update();
  }
  function selectNet(id) {
    if (!id || chosen === id) return;
    selectComponent(id);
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
    $("project-summary").textContent = `${project.components.length} component${project.components.length===1?"":"s"} · ${project.nets.length} nets`;
    renderDesign();
    if (connection && !project.connections?.some(w=>w.id===connection)) connection=null;
    const known=new Set([...project.components.flatMap(c=>c.pins.map(p=>p.id)),...(project.power_ports||[]).map(p=>p.id)]);
    if(wireStart&&!known.has(wireStart))wireStart=null;
    renderInspector();
    if (!Panels.isDock) renderCircuit();
    renderTools();
    PCB.update(project,chosen);
    Panels.selection(project.components.find(c=>c.id===chosen));
    markSimulation(project.components.find(c=>c.id===chosen));
  }
  // A product design says where it comes from, and what it could not place
  function renderDesign() {
    const box = $("project-design"), d = project.design;
    box.replaceChildren(); box.hidden = !d;
    if (!d) return;
    const head = document.createElement("b"); head.textContent = "Product design";
    const what = document.createElement("p");
    what.textContent = `${d.device.toUpperCase()} in ${d.package}, with the circuit its data sheet asks for (${Object.keys(d.documents).join(", ")}).`;
    box.append(head, what);
    if (d.orderable?.orderable?.length) {
      const order = document.createElement("p"); order.textContent = "Orderable: " + d.orderable.orderable.join(", ");
      box.append(order);
    }
    for (const x of d.pending || []) {
      const row = document.createElement("p"); row.className = "design-pending";
      row.textContent = `${x.ref} · ${x.role}: not in the graph yet (${x.why.split(":")[0]}).`;
      row.title = x.source; box.append(row);
    }
  }
  function renderNet(panel, net) {
    const title = document.createElement("h3"); title.textContent = "Net " + net.name;
    const subtitle = document.createElement("p"); subtitle.className = "project-muted";
    subtitle.textContent = `${net.pins.length} pin${net.pins.length===1?"":"s"}${net.rails.length?" · supply "+net.rails.join(", "):""}`;
    const rows = document.createElement("div"); rows.className = "project-pin-list";
    for (const c of project.components) for (const pin of c.pins) {
      if (!net.pins.includes(pin.id)) continue;
      const row = document.createElement("button"); row.type = "button"; row.className = "project-pin";
      const a = document.createElement("span"); a.textContent = `${c.ref} · ${pin.number===pin.name.toLowerCase()?pin.name:pin.number+" "+pin.name}`;
      const b = document.createElement("span"); b.textContent = c.name.replace(/\s*\(.*$/, "");
      row.append(a, b); row.onclick = () => selectComponent(c.id); rows.append(row);
    }
    const note = document.createElement("p"); note.className = "project-muted";
    note.textContent = "The same net is selected in Circuit, PCB and Simulation.";
    const signal = document.createElement('section'); signal.className = 'project-net-signal';
    signal.setAttribute('aria-label', 'Simulated signal');
    const heading = document.createElement('h4'); heading.textContent = 'Simulated signal';
    signalValue = document.createElement('p'); signalValue.id = 'project-net-value';
    signalChart = svgEl('svg', {viewBox:'0 0 400 48', role:'img'});
    signalCaption = document.createElement('p'); signalCaption.className = 'project-muted';
    signal.append(heading, signalValue, signalChart, signalCaption);
    signalBinding = PCBProbe.netBinding(project, net.id);
    const key = JSON.stringify([project.id, net.id, signalBinding]);
    if (key !== signalKey) { signalHistory.clear(); signalKey = key; }
    panel.append(title, subtitle, signal, rows, note);
    renderSignal();
  }
  function renderSignal() {
    if (!signalValue || !signalBinding) return;
    const reading = signalModel.read(signalBinding), now = performance.now();
    if (signalValue.textContent !== reading.text) signalValue.textContent = reading.text;
    signalHistory.record(reading.level, now);
    const history = signalHistory.view(now);
    signalChart.replaceChildren();
    for (const [level,y] of [['HIGH',10],['LOW',38]]) {
      signalChart.append(svgEl('text', {x:0,y:y+3,'font-size':8}, level));
      signalChart.append(svgEl('line', {x1:32,y1:y,x2:392,y2:y}));
    }
    for (const points of history.paths) signalChart.append(svgEl('polyline', {points:points.map(([x,y])=>`${x+32},${y}`).join(' ')}));
    if (!history.paths.length) signalChart.append(svgEl('text', {x:45,y:27,'font-size':10}, 'No digital samples'));
    signalChart.setAttribute('aria-label', `Sampled digital history: ${history.changes} observed changes over 10 seconds. Host arrival times.`);
    signalCaption.textContent = `Simulation only · last 10 s · ${history.changes} observed change${history.changes===1?'':'s'}. History uses host arrival times.`;
  }
  function renderInspector() {
    if (chosen !== inspectedSelection) {
      $('inspector-pane').scrollTop = 0;
      inspectedSelection = chosen;
    }
    signalValue = signalChart = signalCaption = null;
    const panel = $("component-details"); panel.replaceChildren();
    const net = chosenNet();
    if (net) { renderNet(panel, net); return; }
    signalBinding = null; signalKey = ''; signalHistory.clear();
    const c = project.components.find(c => c.id === chosen);
    if (!c) {
      panel.textContent = "Select a component to inspect its package and connections.";
      return;
    }
    const title = document.createElement("h3"); title.textContent = c.name;
    const subtitle = document.createElement("p"); subtitle.className = "project-muted";
    const host = c.host && project.components.find(h => h.id === c.host.component);
    subtitle.textContent = `${c.ref} · ${c.host ? `Click board on ${host?.ref||"its board"} ${c.host.header}` : c.kind === "assembly" ? (c.source.startsWith("twin:") ? "Development board" : "Click board, wired") : c.kind === "mcu" ? "Bare MCU" : "Circuit part"}`;
    panel.append(title, subtitle);
    const dl = document.createElement("dl");
    const field = (name, value) => {
      const dt = document.createElement("dt"), dd = document.createElement("dd");
      dt.textContent = name; dd.textContent = String(value); dl.append(dt, dd);
    };
    const state = project.pcb_states?.[c.id];
    field("Package", c.package?.name || "Not assigned");
    field("PCB footprint", c.footprint || (state ? state.label : "Not assigned"));
    field("Pins / terminals", c.pins.length);
    for (const [name, value] of Object.entries(c.properties)) {
      if (name === "chip_setup") continue;
      field(name.replaceAll("_", " "), name === "firmware" && value ? String(value).split(/[\\/]/).pop() : value || (name === "firmware" ? "Not loaded" : "—"));
    }
    if (c.design) { field("Role", c.design.role); field("From", c.design.source); }
    panel.append(dl);
    if (state && state.state === "prototype") {
      const why = document.createElement("p"); why.className = "project-muted"; why.textContent = state.detail; panel.append(why);
    }
    const pinSection=document.createElement("details");pinSection.className="tool-section";
    pinSection.open=!!wireStart||(pinSections.get(c.id)??view==="circuit");
    const nets=document.createElement("summary");nets.textContent="Pins and connections";pinSection.append(nets);
    pinSection.ontoggle=()=>pinSections.set(c.id,pinSection.open);
    const pinBody=document.createElement("div");pinBody.className="tool-section-body";pinSection.append(pinBody);panel.append(pinSection);
    if(c.kind!=="part"){
      // Off by default: the symbol shows its whole pinout to wire to
      const hide=document.createElement("label");hide.className="project-hide-unused";
      const box=document.createElement("input");box.type="checkbox";box.checked=hidesUnused(c.id);
      box.setAttribute("aria-label",`Hide unused pins of ${c.ref}`);
      box.onchange=()=>{
        const list=new Set(project.views.circuit.hide_unused||[]);
        box.checked?list.add(c.id):list.delete(c.id);
        project.views.circuit.hide_unused=[...list].sort();
        update({hide_unused:{component:c.id,hidden:box.checked}});
        render();if(!Panels.isDock)$("circuit-fit").click();
      };
      hide.append(box,document.createTextNode(" Hide unused pins"));
      pinBody.append(hide);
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
      const p = document.createElement("span"); p.textContent = pin.number===pin.name.toLowerCase() ? pin.name : `${pin.number} · ${pin.name}`;
      const n = document.createElement("span"); n.textContent = net?.name || (pin.connectable===false?(pin.name==='NC'?'NC':'Unavailable'):"Open");
      if (pin.connectable === false) row.title = pin.name === 'NC'
        ? 'Intentionally unconnected terminal; no simulator signal.'
        : 'No verified simulator mapping for this terminal.';
      if (net) {
        // The net's name selects the net, in every view
        n.className = "project-pin-net"; n.title = "Select net " + net.name;
        n.onclick = e => { e.stopPropagation(); selectNet(net.id); };
      }
      row.onclick=()=>wirePin(pin.id);
      row.append(p, n); rows.append(row);
    }
    filter.oninput=()=>{for(const row of rows.children)row.hidden=!row.dataset.search.includes(filter.value.toLowerCase());};
    pinBody.append(filter,rows);
    const note = document.createElement("p"); note.className = "project-muted";
    note.textContent = "Shared selection across Circuit, PCB, and Simulation."; panel.append(note);
    if (c.source.startsWith("twin:") || c.source.startsWith("slot:")) {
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
  // Which pins are in use, and how a Click docks to its board: a Click
  // sits beside the board (first left, second right, ...), on the side its
  // header's group of pins is drawn, its pins facing the board.
  function circuitPlan() {
    const used = new Set(), dock = new Map(), plug = new Map(), groupSides = new Map();
    for (const w of project.connections || []) {
      used.add(w.a); used.add(w.b);
      if (w.kind === "plug") plug.set(w.a, w.b);
    }
    if (wireStart) used.add(wireStart);
    const count = new Map();
    for (const m of project.components) {
      if (!m.host) continue;
      const k = count.get(m.host.component) || 0; count.set(m.host.component, k + 1);
      if (!groupSides.has(m.host.component)) groupSides.set(m.host.component, {});
      const sides = groupSides.get(m.host.component);
      if (!(m.host.header in sides)) sides[m.host.header] = k % 2;
      dock.set(m.id, { host: m.host.component, side: k % 2, index: k });
    }
    return { used, dock, plug, groupSides };
  }
  function renderCircuit() {
    if (drag) return;
    const svg = $("circuit-svg"); svg.replaceChildren();
    $("circuit-empty").hidden = !!project.components.length;
    const locations = {}, directions = {}, obstacles = [], wirePaths = [], shapes = [], wires = svgEl("g", {class:"project-nets"});
    svg.append(wires);
    let right = 600, bottom = 360, left=-40, top=-120;
    const net = chosenNet(), netPins = new Set(net?.pins || []);
    for (const port of project.power_ports || []) if (net?.rails.includes(port.name)) netPins.add(port.id);
    const terminal=(group,pin,x,y)=>{
      const target=svgEl("g",{role:"button",tabindex:pin.connectable===false?-1:0,"aria-label":`Connect ${pinName(pin.id)}`,class:`schematic-pin${wireStart===pin.id?" armed":""}${pin.connectable===false?" unavailable":""}${netPins.has(pin.id)?" in-net":""}`,"data-pin":pin.id});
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
    // Geometry first: a docked Click takes its place from its board's
    const plan = circuitPlan(), geometries = new Map(), places = new Map(), home = new Map();
    const annotate = c => ({...c, groupSides: plan.groupSides.get(c.id), pins: c.pins.map(p => ({...p, used: plan.used.has(p.id)}))});
    for (const c of project.components) {
      if (c.host) continue;
      geometries.set(c.id, Schematic.symbol(annotate(c), hidesUnused(c.id)));
      places.set(c.id, project.views.circuit.placements[c.id] || [80,80]);
    }
    for (const c of project.components) {
      if (!c.host) continue;
      // Each pin on the row of the board pin it sits on, where that pin is
      // on the side the Click is docked: the contacts are straight lines.
      // The rest (a supply, a pin on another side) follow in socket order.
      const d = plan.dock.get(c.id), host = geometries.get(d.host), at = places.get(d.host) || [80,80];
      const facing = new Map((host?.pins || []).filter(q => q.side === d.side).map(q => [q.id, q.y]));
      const ys = c.pins.map(p => facing.get(plan.plug.get(p.id))).filter(y => y !== undefined);
      const top = ys.length ? Math.min(...ys) : null, taken = new Set();
      const annotated = annotate(c);
      annotated.face = 1 - d.side;
      for (const p of annotated.pins) {
        const y = facing.get(plan.plug.get(p.id));
        const row = y === undefined ? undefined : Math.round((y - top) / host.rowPitch);
        if (row !== undefined && !taken.has(row)) { p.row = row; taken.add(row); }
      }
      const geometry = Schematic.symbol(annotated, hidesUnused(c.id));
      geometries.set(c.id, geometry);
      const saved = project.views.circuit.placements[c.id];
      if (saved || !host) { places.set(c.id, saved || [80,80]); continue; }
      const y = at[1] + (top !== null ? top - geometry.firstRow : Math.floor(d.index / 2) * (geometry.height + 30));
      places.set(c.id, [d.side ? at[0] + host.width + 110 : at[0] - geometry.width - 110, y]);
    }
    for (const c of project.components) {
      const at = places.get(c.id), geometry = geometries.get(c.id);
      const {width,height}=geometry;
      const [x,y] = at;
      const obstacleIndex=obstacles.length;
      obstacles.push(c.kind==="part"?[x+40,y+32,x+width-40,y+100]:[x+20,y+35,x+width-20,y+height-30]);
      right = Math.max(right, x+width+90); bottom = Math.max(bottom, y+height+60);
      left=Math.min(left,x-60);top=Math.min(top,y-60);
      const g = svgEl("g", {class:`project-symbol${c.id === chosen ? " selected" : ""}${c.host ? " docked" : ""}`, "data-component":c.id,transform:`translate(${x} ${y})`});
      g.append(geometry.g);
      geometry.pins.forEach(pin=>{
        terminal(g,pin,pin.x,pin.y);locations[pin.id]=[x+pin.x,y+pin.y];
        directions[pin.id]=pin.x<=20?[-1,0]:pin.x>=width-20?[1,0]:pin.y<=30?[0,-1]:[0,1];
        home.set(pin.id,{g,x:pin.x,y:pin.y});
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
    // Draw explicit edges, never a fictitious tree for a net: the bench's
    // wires (editable) and a socket's contacts (the Click comes off in
    // Simulation). An edge to a supply is a flag at the pin, as on a
    // schematic, not a line across the sheet to the supply's symbol.
    const ports = new Map((project.power_ports || []).map(p => [p.id, p.name]));
    for (const w of project.connections||[]) {
      const a=locations[w.a],b=locations[w.b];
      const plugged=w.kind==="plug";
      const supply=ports.has(w.b)?w.b:ports.has(w.a)?w.a:null, pinned=supply===w.b?w.a:w.b;
      if(supply&&!ports.has(pinned)){
        const at=home.get(pinned);if(!at)continue;
        const flag=Schematic.flag(ports.get(supply),directions[pinned][0]>0);
        flag.setAttribute("transform",`translate(${at.x} ${at.y})`);   // moves with its symbol
        flag.dataset.connection=w.id;flag.dataset.kind=w.kind;
        if(netPins.has(pinned))flag.classList.add("net-selected");
        if(connection===w.id)flag.classList.add("selected");
        flag.append(svgEl("title",{},`${pinName(pinned)} → ${ports.get(supply)}${plugged?" (socket contact)":""}`));
        flag.addEventListener("pointerdown",e=>e.stopPropagation());
        flag.addEventListener("click",e=>{
          e.stopPropagation();wireStart=null;connection=plugged?null:w.id;
          const id=netOf(pinned)?.id;
          if(id&&id!==chosen)selectNet(id);else render();
        });
        at.g.append(flag);continue;
      }
      if(!a||!b)continue;
      const d=Schematic.route(a,b,directions[w.a],directions[w.b],obstacles);
      const g=svgEl("g",{class:`circuit-wire${plugged?" plug":""}${connection===w.id?" selected":""}${netPins.has(w.a)||netPins.has(w.b)?" net-selected":""}`,"data-connection":w.id,"data-kind":w.kind});
      const ink=svgEl("path",{d,class:"wire-ink"}),hit=svgEl("path",{d,class:"wire-hit"});
      g.append(ink,hit,svgEl("title",{},`${pinName(w.a)} → ${pinName(w.b)}${plugged?" (socket contact)":""}`));
      wirePaths.push({wire:w,ink,hit});
      g.addEventListener("click",e=>{
        e.stopPropagation();wireStart=null;connection=plugged?null:w.id;
        const id=netOf(w.a)?.id||netOf(w.b)?.id;
        if(id&&id!==chosen)selectNet(id);else render();
      });
      wires.append(g);
    }
    svg.append(...shapes);
    pinLocations=locations;
    svg.append(svgEl("path",{id:"wire-preview",class:"wire-preview",hidden:""}));
    const nextSignature=project.components.map(c=>c.id+(hidesUnused(c.id)?"-":"")).join();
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
    if(Panels.designView&&Panels.designView!=="simulation")return;
    document.body.classList.remove("palette-closed");
    $("pal-q").focus();
  }
  function init() {
    document.body.dataset.designView=view;
    document.querySelectorAll("#design-tabs button").forEach(b=>b.onclick=()=>setView(b.dataset.view));
    $("add-on-bench").onclick=addOnBench; $("circuit-add").onclick=addOnBench;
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
  return {init, selectComponent, showView:setView, signal(message) {
    if (!['workspace','benchstate','status','levels','pins','clickstate','reset','disconnected'].includes(message.type)) return;
    signalModel.message(message);
    if (message.type === 'workspace' || message.type === 'disconnected') signalHistory.record(undefined, performance.now());
    renderSignal();
  }, revealProbe(net,gpio,next){
    const key=gpio?.match(/^pin:([^/]+)\//)?.[1];
    if(next==='simulation'&&key&&twins[key])select(key);
    if(net)selectNet(net);
    setView(next);
  }, project(data) {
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
  }, selectSource(source){
    // What Simulation calls it: "slot:b1/ext1" is the Click on that socket
    const c=project?.components.find(c=>c.source===source);
    if(c&&chosen!==c.id)selectComponent(c.id);
  }, selectEnd(end){
    // A bench end ("r1.a", "hole:b1/EXT1.5"): the net it is on
    const pin=project?.components.flatMap(c=>c.pins).find(p=>p.endpoints.includes(end));
    const net=pin?netOf(pin.id):project?.nets.find(n=>end.startsWith("rail:")&&n.rails.includes(end.slice(5)));
    if(net)selectNet(net.id);
  }, selectNet, wireState(state){
    wireStart=typeof state.start==="string"?state.start:null;
    connection=typeof state.connection==="string"?state.connection:null;
    render();
  }, expand(){
    // Which symbols hide their unused pins is in the project now (every
    // panel gets it with the project); a relayed "expand-symbol" redraws
    render();
  }};
})();
