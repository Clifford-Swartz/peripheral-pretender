// Shared tools in dockable VS Code views, or collapsible browser panels.
// Copyright (c) 2026 Clifford Swartz. MIT License.
"use strict";
const Panels = (() => {
  const $=id=>document.getElementById(id);
  const requested=document.body.dataset.surface||new URLSearchParams(location.search).get("surface");
  const surface=["canvas","circuit","pcb","simulation","inspector","console","timeline"].includes(requested)?requested:"browser";
  const designView=["circuit","pcb","simulation"].includes(surface)?surface:null;
  const isDock=["inspector","console","timeline"].includes(surface);
  const native=document.body.dataset.host==="vscode";
  let host=null, lastWire="", inspectorOpen=false, instrument=null, ready=false, synced=!native;
  function move(parent,...ids){for(const id of ids){const node=$(id);if(node)parent.appendChild(node);}}
  function section(parent,id,title,...ids){
    const details=document.createElement("details");details.id=id;details.className="tool-section";
    const summary=document.createElement("summary");summary.textContent=title;details.append(summary);
    const content=document.createElement("div");content.className="tool-section-body";move(content,...ids);
    details.append(content);parent.append(details);return details;
  }
  let requestId=0;
  const pending=new Map();
  async function request(req){
    if(!native){
      const response=await fetch(new URL("/api/request",document.baseURI),{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(req)});
      if(!response.ok)throw new Error(await response.text());
      return;
    }
    if(!host)throw new Error("Workspace connection is not ready");
    return new Promise((resolve,reject)=>{
      const id=String(++requestId);
      const timer=setTimeout(()=>{pending.delete(id);reject(new Error("Simulator did not respond. Reopen the workspace."));},20000);
      pending.set(id,{resolve,reject,timer});post({type:"engine-request",id,request:req});
    });
  }
  async function exportBoard(mode){
    if(native)return new Promise((resolve,reject)=>{
      const id='export-'+(++requestId);
      const timer=setTimeout(()=>{pending.delete(id);reject(new Error("Export timed out."));},300000);
      pending.set(id,{resolve,reject,timer});post({type:'pcb-export',id,mode});
    });
    const response=await fetch(new URL('/api/pcb/export?mode='+encodeURIComponent(mode),document.baseURI));
    if(!response.ok)throw new Error(await response.text());
    const blob=await response.blob(),url=URL.createObjectURL(blob),link=document.createElement('a');
    link.href=url;link.download=response.headers.get('Content-Disposition')?.match(/filename="([^"]+)"/)?.[1]||'board-manufacturing.zip';
    document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
    return {downloaded:true};
  }
  function post(message){if(host)host.postMessage(message);}
  function openDesign(view,beside=false){if(native)post({type:"open-design",view,beside});}
  function update(){
    $("inspector-pane").hidden=(native||isDock)?surface!=="inspector":!inspectorOpen;
    $("project-inspector").hidden=false;$("side").hidden=false;
    if(surface==="console")$("serial-pane").hidden=false;
    if(!native&&!isDock){
      $("browser-instruments").hidden=!instrument;
      $("serial-pane").hidden=instrument!=="console";
      $("timeline").hidden=instrument!=="timeline";
    }
    $("open-inspector").setAttribute("aria-pressed",String(!native&&inspectorOpen));
  }
  function show(which){
    if(native){post({type:"show-tool",surface:which});return;}
    if(which==="inspector"){
      inspectorOpen=!inspectorOpen;
      try{localStorage.setItem("pp.inspector.open",JSON.stringify(inspectorOpen));}catch(_){/* private */}
    }else{
      instrument=instrument===which?null:which;
      Timeline.toggle(instrument==="timeline");
    }
    update();
  }
  function closeTool(){
    if(native){post({type:"close-tool"});return;}
    inspectorOpen=false;instrument=null;Timeline.toggle(false);update();
    try{localStorage.setItem("pp.inspector.open","false");}catch(_){}
  }
  function closeButton(parent,label){
    const button=document.createElement("button");button.textContent="× Close";
    button.setAttribute("aria-label",label);button.style.cssText="float:right;margin:4px";
    button.onclick=closeTool;parent.prepend(button);
  }
  function refresh(){
    const tv=twins[selected], board=tv?.board;
    if($("design-window-target"))$("design-window-target").textContent=board?.name||"Electronics workspace";
    $("panel-target").textContent=tv?`${tv.key} · ${board.name}`:"No firmware target selected";
    const chosen=workspaceMsg?.project?.components.find(c=>c.id===workspaceMsg.project.ui.selected);
    const isChip=!!tv&&board.kind==="chip"&&(!chosen||chosen.source.startsWith("twin:"));
    $("simulation-settings").hidden=!isChip;
    $("model-details").hidden=!isChip;
    $("model-details-text").textContent=board?.simulation_note||"";
    $("module-tools").hidden=!tv||$("clicks-head").hidden;
    $("python-tools").hidden=!board?.circuitpython;
    $("visualizer-tools").hidden=$("dv-head").hidden;
    $("fault-tools").hidden=!tv;
    if(tv?.faultError)$("fault-tools").open=true;
    const running=tv?.status.state==="running";
    $("firmware-name").textContent=tv?.status.elf||"No firmware loaded";
    $("firmware-restart").disabled=!tv;
    $("firmware-stop").disabled=!running;
    $("instrument-target").textContent=tv?`${tv.key} · ${board.name}`:"No firmware target selected";
    update();
  }
  async function firmware(action){
    const tv=twins[selected];if(!tv)return;
    $("firmware-error").textContent="";
    try{
      await request({type:"firmware-control",twin:tv.key,action});
    }catch(e){$("firmware-error").textContent=e.message;}
  }
  function init(){
    document.body.dataset.surface=surface;
    if(native&&typeof acquireVsCodeApi==="function")host=acquireVsCodeApi();
    if(native&&designView){
      const toolbar=document.createElement("div");toolbar.id="design-window-tools";
      const picker=document.createElement("select");picker.setAttribute("aria-label","Workspace view");
      const beside=document.createElement("select");beside.setAttribute("aria-label","Open beside");
      beside.add(new Option("Open beside…",""));
      for(const [value,label] of [["circuit","Circuit"],["pcb","PCB"],["simulation","Simulation"],["code","Code…"],["chat","AI Assistant"]]){
        picker.add(new Option(label,value));beside.add(new Option(label,value));
      }
      picker.value=designView;
      picker.onchange=()=>{openDesign(picker.value);picker.value=designView;};
      beside.onchange=()=>{if(beside.value)openDesign(beside.value,true);beside.value="";};
      const target=document.createElement("span");target.id="design-window-target";
      toolbar.append(picker,beside,target);$("design-bar").after(toolbar);
    }
    try{inspectorOpen=JSON.parse(localStorage.getItem("pp.inspector.open")||"false");}catch(_){/* private */}
    const inspector=document.createElement("aside");inspector.id="inspector-pane";inspector.setAttribute("aria-label","Inspector");
    const target=document.createElement("p");target.id="panel-target";target.className="tool-target";inspector.append(target);
    closeButton(inspector,"Close Inspector");
    move(inspector,"project-inspector");
    const side=$("side");inspector.append(side);document.querySelector("body > main").append(inspector);
    section(side,"simulation-settings","Simulation settings","chip-setup");
    const model=section(side,"model-details","Model details");
    const note=document.createElement("p");note.id="model-details-text";model.lastChild.append(note);
    const modules=section(side,"module-tools","Attached modules","hint","clicks-head","clicks");
    modules.open=true;
    inspector.insertBefore(modules,$("project-inspector"));
    section(side,"python-tools","CircuitPython files","files-head","files");
    $("python-tools").open=true;
    const faultHeading=$("faults").previousElementSibling;faultHeading.hidden=true;
    section(side,"fault-tools","Fault injection","faults");
    const instruments=document.createElement("section");instruments.id="browser-instruments";instruments.hidden=true;
    instruments.innerHTML='<div class="instrument-tabs"><button id="serial-tab">Serial / Data</button><button id="timeline-tab">Timeline</button><button id="instruments-close" aria-label="Close instruments">×</button></div><div id="instrument-target" class="tool-target"></div>';
    const serial=document.createElement("div");serial.id="serial-pane";
    const oldSerialHeading=$("console").previousElementSibling;
    const h=document.createElement("h2");h.textContent="Serial ";move(h,"vcom");serial.append(h);
    oldSerialHeading.remove();
    move(serial,"console","send");
    section(serial,"visualizer-tools","Data visualizer","dv-head","dv");
    instruments.append(serial);move(instruments,"timeline");document.body.append(instruments);
    move($("firmware-file"),"drop");
    $("drop").querySelector("strong").textContent="Firmware";
    $("drop").querySelector("label").firstChild.textContent="Choose ELF…";
    $("drop").querySelector("span").firstChild.textContent="";
    if(isDock){
      const root=document.createElement("div");root.id="dock-root";document.body.append(root);
      if(surface==="inspector")root.append(inspector);
      else if(surface==="console"){move(root,"instrument-target");root.append(serial);}
      else{move(root,"instrument-target","timeline");}
      if(surface!=="inspector")closeButton(root,"Close tools panel");
    }
    $("open-inspector").onclick=()=>show("inspector");
    $("open-console").onclick=()=>show("console");
    // Capture so the original timeline handler does not open a hidden inline pane.
    $("tl-toggle").addEventListener("click",e=>{e.stopImmediatePropagation();show("timeline");});
    $("serial-tab").onclick=()=>{instrument="console";Timeline.toggle(false);update();};
    $("timeline-tab").onclick=()=>{instrument="timeline";Timeline.toggle(true);update();};
    $("instruments-close").onclick=()=>{instrument=null;Timeline.toggle(false);update();};
    $("tl-close").addEventListener("click",e=>{e.stopImmediatePropagation();instrument=null;Timeline.toggle(false);update();});
    $("firmware-restart").onclick=()=>firmware("restart");
    $("firmware-stop").onclick=()=>firmware("stop");
    window.addEventListener("message",e=>{
      const m=e.data;if(!m||typeof m!=="object")return;
      if(m.type==="engine-response"){
        const item=pending.get(m.id);if(!item)return;
        clearTimeout(item.timer);pending.delete(m.id);
        m.error?item.reject(new Error(m.error)):item.resolve(m.result);
      }else if(m.type==="wire-state"){
        synced=true;
        lastWire=JSON.stringify({start:m.start,connection:m.connection});
        Studio.wireState(m);
      }else if(m.type==="expand-symbol")Studio.expand(m.component,m.expanded);
    });
    update();
  }
  return {init,isDock,surface,native,designView,openDesign,update,refresh,show,request,exportBoard,
    afterInit(){Timeline.toggle(surface==="timeline");update();},
    selection(c){
      // The graph message is more recent than the workspace snapshot on simple selection changes.
      if(workspaceMsg?.project)workspaceMsg.project.ui.selected=c?.id||null;
      refresh();
      if(native&&!ready&&(["canvas","inspector"].includes(surface)||designView)){
        ready=true;post({type:"tools-ready"});
      }
    },
    wireState(start,connection){
      if(!native||!synced||(!["canvas","inspector"].includes(surface)&&!designView))return;
      const value=JSON.stringify({start,connection});if(lastWire===value)return;
      lastWire=value;post({type:"wire-state",start,connection});
    },
    expand(component,expanded){post({type:"expand-symbol",component,expanded});}
  };
})();
