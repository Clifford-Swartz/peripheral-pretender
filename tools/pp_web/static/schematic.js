// Circuit symbol geometry. Copyright (c) 2026 Clifford Swartz. MIT License.
"use strict";
const Schematic = (() => {
  const el = (name, attrs={}, text=null) => {
    const e=document.createElementNS("http://www.w3.org/2000/svg",name);
    for(const [k,v] of Object.entries(attrs)) e.setAttribute(k,v);
    if(text!==null)e.textContent=text;
    return e;
  };
  function value(c) {
    const p=c.properties;
    const metric=(v,u)=>{
      for(const [n,s] of [[1e6,"M"],[1e3,"k"],[1, ""],[1e-3,"m"],[1e-6,"µ"],[1e-9,"n"],[1e-12,"p"]]){
        if(Math.abs(v)>=n*.999)return `${+(v/n).toFixed(3)} ${s}${u}`;
      }
      return `${v} ${u}`;
    };
    if(p.henries!==undefined)return metric(p.henries,"H");
    if(p.farads!==undefined)return metric(p.farads,"F");
    if(p.ohms!==undefined)return metric(p.ohms,"Ω");
    return c.properties.device?.toUpperCase()||c.name;
  }
  function symbol(c, allPins=false) {
    const g=el("g",{class:"schematic-geometry"});
    const path=d=>g.append(el("path",{d}));
    const text=(x,y,t,cls="")=>g.append(el("text",{x,y,class:cls,"text-anchor":"middle"},t));
    const type=c.kind==="part" ? c.model.split(":")[0] : "block";
    const common=["resistor","capacitor","inductor","led","diode","button","switch","pot","motor","voltmeter","nmos"];
    if(common.includes(type)) {
      g.append(el("rect",{x:38,y:30,width:124,height:76,class:"symbol-drag-area"}));
      text(100,23,c.ref,"project-ref");
      text(100,113,value(c),"symbol-value");
      let coords={a:[20,65],b:[180,65]};
      if(type==="resistor"||type==="pot"){
        path("M20 65H65M135 65H180");g.append(el("rect",{x:65,y:53,width:70,height:24,class:"iec-resistor"}));
        if(type==="pot"){coords.w=[100,155];path("M100 155V81M95 90L100 81L105 90");}
      } else if(type==="capacitor") path("M20 65H93M107 65H180M93 43V87M107 43V87");
      else if(type==="inductor") path("M20 65H60a10 10 0 0 1 20 0a10 10 0 0 1 20 0a10 10 0 0 1 20 0a10 10 0 0 1 20 0H180");
      else if(type==="led"||type==="diode") {
        coords={a:[20,65],k:[180,65]};path("M20 65H80M114 65H180M80 47V83L114 65ZM114 45V85");
        if(type==="led")path("M116 46L133 29M125 30L133 29L132 37M129 53L146 36M138 37L146 36L145 44");
      } else if(type==="button") path("M20 65H70M130 65H180M70 60V70M130 60V70M70 48H130M100 48V36");
      else if(type==="switch")path(c.properties.on?"M20 65H180":"M20 65H70L123 38M130 65H180");
      else if(type==="motor"||type==="voltmeter") {
        coords=type==="motor"?{a:[20,65],b:[180,65]}:{p:[20,65],n:[180,65]};
        path("M20 65H73M127 65H180");g.append(el("circle",{cx:100,cy:65,r:27}));text(100,70,type==="motor"?"M":"V");
      } else if(type==="nmos") {
        coords={g:[20,65],d:[145,20],s:[145,130]};
        path("M20 65H81M81 42V88M90 41V89M90 47H145V20M90 83H145V130M90 65H120M100 59L90 65L100 71");
      }
      const pins=c.pins.map(p=>({...p,x:coords[p.number]?.[0]??20,y:coords[p.number]?.[1]??65}));
      return {g,pins,width:200,height:type==="pot"||type==="nmos"?165:133};
    }
    // MCUs/assemblies expose every pin when selected. Other symbols can
    // collapse unused pins; the inspector always offers all terminals.
    const shown=allPins ? c.pins : c.pins.filter((p,i)=>p.used||i<8).slice(0,16);
    const height=Math.max(110,70+Math.ceil(shown.length/2)*24);
    g.append(el("rect",{x:20,y:35,width:210,height:height-40,class:"ic-body"}));
    text(125,18,c.ref,"project-ref");text(125,59,(c.properties.device?.toUpperCase()||c.name).slice(0,25));
    if(!shown.length)text(125,90,`${c.pins.length} pins · select to expand`,"project-symbol-note");
    const pins=shown.map((p,i)=>{
      const side=i%2, y=83+Math.floor(i/2)*24, x=side?250:0;
      path(`M${x} ${y}H${side?230:20}`);
      const label=el("text",{x:side?220:30,y:y-5,"text-anchor":side?"end":"start",class:"project-pin-label"},`${p.number} ${p.name}`.slice(0,20));
      label.append(el("title",{},`${p.number} · ${p.name}`));g.append(label);
      return {...p,x,y};
    });
    if(!allPins&&c.pins.length>shown.length)text(125,height+14,`${c.pins.length-shown.length} pins collapsed`,"project-symbol-note");
    return {g,pins,width:250,height:height+30};
  }
  function power(port) {
    const g=el("g",{class:"schematic-power"});
    const d=port.name==="GND"?"M0 0V16M-18 16H18M-12 23H12M-6 30H6":"M0 0V-18M-13 -18L0 -32L13 -18Z";
    g.append(el("path",{d}));g.append(el("text",{x:25,y:port.name==="GND"?22:-18},port.name==="3V3"?"VDD (3V3)":port.name==="5V"?"+5 V":"GND"));
    return g;
  }
  function route(a,b,da,db,obstacles) {
    const start=[a[0]+da[0]*22,a[1]+da[1]*22];
    const end=[b[0]+db[0]*22,b[1]+db[1]*22];
    const xs=new Set([(start[0]+end[0])/2]),ys=new Set([(start[1]+end[1])/2]);
    for(const r of obstacles){xs.add(r[0]-14);xs.add(r[2]+14);ys.add(r[1]-14);ys.add(r[3]+14);}
    const candidates=[
      [start,[end[0],start[1]],end], [start,[start[0],end[1]],end],
      ...[...xs].map(x=>[start,[x,start[1]],[x,end[1]],end]),
      ...[...ys].map(y=>[start,[start[0],y],[end[0],y],end])];
    const hits=(p,q,r)=>p[0]===q[0]
      ? p[0]>r[0]&&p[0]<r[2]&&Math.max(p[1],q[1])>r[1]&&Math.min(p[1],q[1])<r[3]
      : p[1]>r[1]&&p[1]<r[3]&&Math.max(p[0],q[0])>r[0]&&Math.min(p[0],q[0])<r[2];
    const clean=candidates.filter(points=>points.every((p,i)=>!i||!obstacles.some(r=>hits(points[i-1],p,r))));
    const length=points=>points.reduce((sum,p,i)=>i?sum+Math.abs(p[0]-points[i-1][0])+Math.abs(p[1]-points[i-1][1]):sum,0);
    clean.sort((p,q)=>length(p)-length(q));
    const points=[a,...(clean[0]||candidates[0]),b];
    return points.map((p,i)=>`${i?"L":"M"}${p[0]} ${p[1]}`).join(" ");
  }
  return {symbol,power,route};
})();
