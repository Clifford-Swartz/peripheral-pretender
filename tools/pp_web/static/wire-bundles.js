// Cosmetic wire routing: endpoint identities and electrical nets never change.
"use strict";
const WireBundles = (() => {
  const key = pair => JSON.stringify([...pair].sort());
  function route(a, b, pair, ties, unit) {
    const dx = b[0]-a[0], dy = b[1]-a[1];
    const relevant = ties.filter(t => t.members.some(w => key(w) === key(pair)))
      .sort((u,v) => (u.x-v.x)*dx + (u.y-v.y)*dy);
    const points = [a];
    for (const t of relevant) {
      const rad = t.angle * Math.PI/180, along = [Math.cos(rad),Math.sin(rad)];
      const side = [-along[1],along[0]];
      const lane = t.collapsed ? 0 : (t.members.findIndex(w => key(w) === key(pair))-(t.members.length-1)/2)*6*unit;
      const half = (t.collapsed ? t.length : 18*unit)/2;
      const ends = [-1,1].map(sign => [t.x+along[0]*half*sign+side[0]*lane,t.y+along[1]*half*sign+side[1]*lane]);
      if (dx*along[0]+dy*along[1]<0) ends.reverse();
      points.push(...ends);
    }
    points.push(b);
    return points;
  }
  function path(points) {
    // Round corners while retaining straight, parallel runs through the ties.
    let d = `M${points[0][0]} ${points[0][1]}`;
    for (let i=1;i<points.length-1;i++) {
      const prev=points[i-1],p=points[i],next=points[i+1];
      const before=[p[0]+(prev[0]-p[0])*.12,p[1]+(prev[1]-p[1])*.12];
      const after=[p[0]+(next[0]-p[0])*.12,p[1]+(next[1]-p[1])*.12];
      d+=`L${before[0]} ${before[1]}Q${p[0]} ${p[1]} ${after[0]} ${after[1]}`;
    }
    return d+`L${points.at(-1)[0]} ${points.at(-1)[1]}`;
  }
  function intersects(a,b,c,d) {
    const cross=(p,q,r)=>(q[0]-p[0])*(r[1]-p[1])-(q[1]-p[1])*(r[0]-p[0]);
    if (Math.max(a[0],b[0])<Math.min(c[0],d[0]) || Math.max(c[0],d[0])<Math.min(a[0],b[0]) ||
        Math.max(a[1],b[1])<Math.min(c[1],d[1]) || Math.max(c[1],d[1])<Math.min(a[1],b[1])) return false;
    return cross(a,b,c)*cross(a,b,d)<=0 && cross(c,d,a)*cross(c,d,b)<=0;
  }
  let api, bar, active=false, gesture=null, moving=null, selected=null, past=[], future=[], suppress=false;
  const clone = x => JSON.parse(JSON.stringify(x));
  const ties = () => api.getData().ties || [];
  const el=(tag,attrs={})=>{const e=document.createElementNS("http://www.w3.org/2000/svg",tag);for(const [k,v] of Object.entries(attrs))e.setAttribute(k,v);return e;};
  const at=e=>Workspace.toWorld(e.clientX,e.clientY);
  function change(next, before=ties()) {
    past.push(clone(before)); if(past.length>100)past.shift(); future=[];
    api.getData().ties=next; api.commit(); api.render();
  }
  function history(redo=false) {
    const source=redo?future:past,target=redo?past:future;
    if(!source.length)return;
    target.push(clone(ties()));api.getData().ties=source.pop();selected=null;api.commit();api.render();
  }
  function remove() { change(ties().filter(t=>t.id!==selected)); selected=null; }
  function hitMembers(a,b) {
    return api.getData().wires.filter(pair=>{
      if(api.plugWire(pair))return false;
      const pa=api.endPos(pair[0]),pb=api.endPos(pair[1]);if(!pa||!pb)return false;
      let points=api.routeWire?api.routeWire(pa,pb,pair):route(pa,pb,pair,ties(),api.unit());
      if(!points)return false;
      if(points.length===2) {
        const u=api.partUnit(),len=Math.hypot(pb[0]-pa[0],pb[1]-pa[1]);
        const mid=[(pa[0]+pb[0])/2,(pa[1]+pb[1])/2+Math.min(len*.25,60*u)];
        points=Array.from({length:25},(_,i)=>{const t=i/24;return [(1-t)**2*pa[0]+2*(1-t)*t*mid[0]+t*t*pb[0],(1-t)**2*pa[1]+2*(1-t)*t*mid[1]+t*t*pb[1]];});
      }
      return points.slice(1).some((p,i)=>intersects(a,b,points[i],p));
    });
  }
  function redraw() { api.render(); }
  function render(layer) {
    if(!api)return;
    const valid=new Set(api.getData().wires.map(key));
    for(const t of ties()) {
      const members=t.members.filter(w=>valid.has(key(w)));if(members.length<2)continue;
      const u=api.unit(),g=el("g",{class:`wire-tie${selected===t.id?" selected":""}`,transform:`translate(${t.x} ${t.y}) rotate(${t.angle})`,"data-tie":t.id});
      const width=t.collapsed?12:Math.max(18,members.length*6+8);
      if(t.collapsed){
        const rad=t.angle*Math.PI/180,ends=[-1,1].map(sign=>[t.x+sign*t.length/2*Math.cos(rad),t.y+sign*t.length/2*Math.sin(rad)]);
        if(api.routeCable){const cable=api.routeCable(...ends);if(cable)layer.appendChild(el('path',{d:WireRouter.svg(cable),class:'bundle-cable'}));}
        else g.appendChild(el("path",{d:`M${-t.length/2} 0H${t.length/2}`,class:"bundle-cable"}));
      }
      if(t.collapsed)for(const sign of [-1,1]) {
        const end=el("circle",{cx:sign*t.length/2,cy:0,r:5*u,class:"bundle-end"});
        end.appendChild(el("title"));end.firstChild.textContent="Drag to change cable length";
        end.addEventListener("pointerdown",e=>{if(e.button!==0)return;e.preventDefault();e.stopPropagation();selected=t.id;moving={id:t.id,resize:true,before:clone(ties()),moved:false};redraw();});
        g.appendChild(end);
      }
      const handle=el("rect",{x:-7*u,y:-width*u/2,width:14*u,height:width*u,rx:3*u,class:"tie-handle"});
      const title=el("title");title.textContent=`${members.length} wires · drag to move · R rotates · Delete unties`;
      handle.appendChild(title);g.appendChild(handle);
      const badge=el("text",{x:12*u,y:-width*u/2-5*u,style:`font-size:${12*u}px`,class:"tie-badge"});badge.textContent=`×${members.length}`;g.appendChild(badge);
      g.addEventListener("pointerdown",e=>{if(e.button!==0)return;e.stopPropagation();e.preventDefault();selected=t.id;const p=at(e);moving={id:t.id,start:p,x:t.x,y:t.y,before:clone(ties()),moved:false};redraw();});
      g.addEventListener("click",e=>e.stopPropagation());
      g.addEventListener("contextmenu",e=>{e.preventDefault();e.stopPropagation();selected=t.id;redraw();});
      layer.appendChild(g);
    }
    if(gesture) {
      layer.appendChild(el("path",{d:`M${gesture.start.join(" ")}L${gesture.end.join(" ")}`,class:"tie-cut"}));
    }
    const t=ties().find(t=>t.id===selected);
    bar.querySelector('[data-action="mode"]').setAttribute("aria-pressed",String(active));
    bar.querySelector('[data-action="undo"]').disabled=!past.length;
    bar.querySelector('[data-action="redo"]').disabled=!future.length;
    bar.querySelector('[data-action="collapse"]').disabled=!t;
    bar.querySelector('[data-action="collapse"]').textContent=t?.collapsed?"Show wires":"Collapse cable";
    bar.querySelector('[data-action="rotate"]').disabled=!t;
    bar.querySelector('[data-action="remove"]').disabled=!t;
    bar.querySelector('.tie-help').textContent=gesture?`${hitMembers(gesture.start,gesture.end).length} wires caught`:active?"Drag across two or more wires · Shift makes a cable · Esc cancels":t?`${t.members.length} wires · drag tie to move`:"Ctrl + drag across wires to bundle";
  }
  function init(adapter) {
    api=adapter;bar=document.createElement("div");bar.className="bundle-tools";
    bar.innerHTML='<button data-action="mode" aria-pressed="false">Tie wires</button><button data-action="collapse" disabled>Collapse cable</button><button data-action="rotate" disabled>Rotate tie</button><button data-action="remove" disabled>Untie</button><button data-action="undo" disabled>Undo tie</button><button data-action="redo" disabled>Redo tie</button><span class="tie-help"></span>';
    document.getElementById("bench-pane").prepend(bar);
    bar.addEventListener("click",e=>{const action=e.target.dataset.action;if(!action)return;
      if(action==="mode"){active=!active;selected=null;redraw();return;}
      if(action==="undo"||action==="redo"){history(action==="redo");return;}
      if(action==="remove"){remove();return;}
      const next=clone(ties()),t=next.find(t=>t.id===selected);if(!t)return;
      if(action==="rotate")t.angle=(t.angle+90)%360;
      if(action==="collapse")t.collapsed=!t.collapsed;
      change(next);
    });
    api.canvas.addEventListener("pointerdown",e=>{
      if(document.body.dataset.designView!=="simulation"||e.button!==0||e.target.closest('.wire-tie')||!(active||e.ctrlKey))return;
      if(e.target.closest('button'))return;
      e.preventDefault();e.stopImmediatePropagation();const p=at(e);gesture={start:p,end:p,collapsed:e.shiftKey};redraw();
    },true);
    window.addEventListener("pointermove",e=>{
      if(gesture){e.stopImmediatePropagation();gesture.end=at(e);redraw();}
      if(moving){e.stopImmediatePropagation();const p=at(e),t=ties().find(t=>t.id===moving.id);if(t){
        if(moving.resize){const rad=t.angle*Math.PI/180;t.length=Math.max(1,2*Math.abs((p[0]-t.x)*Math.cos(rad)+(p[1]-t.y)*Math.sin(rad)));}
        else {t.x=moving.x+p[0]-moving.start[0];t.y=moving.y+p[1]-moving.start[1];}
        moving.moved=true;redraw();}}
    },true);
    window.addEventListener("pointerup",e=>{
      if(gesture){e.stopImmediatePropagation();const cut=gesture;gesture=null;active=false;const members=hitMembers(cut.start,cut.end);
        if(members.length>=2){const next=clone(ties()),id=crypto.randomUUID();next.push({id,x:(cut.start[0]+cut.end[0])/2,y:(cut.start[1]+cut.end[1])/2,angle:Math.abs(cut.end[0]-cut.start[0])>Math.abs(cut.end[1]-cut.start[1])?90:0,collapsed:cut.collapsed,length:Math.max(8,80*api.unit()),members});selected=id;change(next);}else redraw();
        suppress=true;active=false;
      }
      if(moving){e.stopImmediatePropagation();const m=moving;moving=null;if(m.moved)change(clone(ties()),m.before);else redraw();suppress=true;}
    },true);
    window.addEventListener("pointercancel",()=>{if(moving)api.getData().ties=moving.before;moving=gesture=null;suppress=false;redraw();});
    api.canvas.addEventListener("click",e=>{if(suppress){e.stopImmediatePropagation();suppress=false;return;}if(selected&&!e.target.closest('.wire-tie')){selected=null;redraw();}},true);
    document.addEventListener("keydown",e=>{
      if(document.body.dataset.designView!=="simulation"||e.target.closest('input,textarea,select'))return;
      if(e.key==="Escape"){if(moving)api.getData().ties=moving.before;moving=gesture=null;active=false;selected=null;redraw();}
      if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==="z"&&(past.length||future.length)){e.preventDefault();e.stopImmediatePropagation();history(e.shiftKey);}
      if(selected&&["Delete","Backspace","r","R"].includes(e.key)){e.preventDefault();e.stopImmediatePropagation();if(e.key.toLowerCase()==="r"){const next=clone(ties());next.find(t=>t.id===selected).angle=(next.find(t=>t.id===selected).angle+90)%360;change(next);}else remove();}
    },true);
  }
  return {key,route,path,intersects,init,render,busy:()=>!!(gesture||moving),
    wirePath(a,b,pair,fallback){const points=route(a,b,pair,ties(),api.unit());return points.length>2?path(points):fallback;}};
})();
if(typeof module!=="undefined")module.exports=WireBundles;
