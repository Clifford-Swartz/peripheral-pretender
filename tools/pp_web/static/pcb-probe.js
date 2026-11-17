// Read-only simulator telemetry for a selected pad or shared circuit net.
'use strict';
const PCBProbe = (() => {
  const gpio = endpoint => {
    const p = /^pin:([^/]+)\/P([A-Z])(\d+)$/.exec(endpoint);
    return p && Number(p[3]) < 32 ? p : null;
  };
  const word = value => Number.isInteger(value) && value >= -0x80000000 && value <= 0xffffffff;
  // Resolve identities from the project graph, never from a displayed net name.
  function netBinding(project, id) {
    const net = project?.nets.find(n => n.id === id);
    if (!net) return null;
    const members = new Set(net.pins), ends = new Set(net.rails.map(r => 'rail:' + r));
    let electrical = false;
    for (const c of project.components) for (const p of c.pins) {
      if (!members.has(p.id)) continue;
      for (const end of p.endpoints) ends.add(end);
      if (c.solver_terminals?.includes(p.number)) electrical = true;
    }
    const endpoints = [...ends].sort(), owners = [...new Set(endpoints.map(e => /^(?:pin|hole|slot):([^/]+)\//.exec(e)?.[1]).filter(Boolean))].sort();
    const binding = {status:'mapped', endpoints, owners};
    if (endpoints.some(e => gpio(e) || e.startsWith('rail:'))) return binding;
    const sources = new Map(), reasons = new Set();
    for (const pads of Object.values(project.pcb_probe_bindings || {})) for (const pad of Object.values(pads)) {
      if (pad.status !== 'mapped' || !pad.endpoints?.some(e => ends.has(e))) continue;
      if (pad.unavailable) reasons.add(pad.unavailable);
      if (pad.telemetry) {
        const s = pad.telemetry;
        sources.set(JSON.stringify([s.kind,s.twin,s.property,s.bit]), s);
      }
    }
    if (sources.size > 1) binding.unavailable = 'Multiple peripheral models claim this net; inspect model bindings.';
    else if (reasons.size) binding.unavailable = [...reasons].sort().join(' ');
    else if (sources.size === 1) binding.telemetry = sources.values().next().value;
    else if (!electrical) binding.unavailable = 'No digital or electrical probe model is registered for these terminals.';
    return binding;
  }
  class Model {
    constructor(){this.clear();}
    clear(){this.targets={};this.nets={};this.solver='';this.connected=false;}
    message(m){
      if(m.type==='disconnected'){this.clear();return;}
      if(m.type==='workspace'){
        this.clear();this.connected=true;
        for(const t of m.twins)this.targets[t.key]={state:t.engine_running?'running':'idle',levels:{},pins:{},clicks:{}};
      }
      if(m.type==='benchstate'){this.nets=m.nets||{};this.solver=m.solver||'dc';}
      if(!m.twin)return;
      const t=this.targets[m.twin]||(this.targets[m.twin]={state:'idle',levels:{},pins:{},clicks:{}});
      if(m.type==='status'){
        if(m.state!=='running'||t.state!=='running'){t.levels={};t.pins={};t.clicks={};}
        if(m.state!=='running')this.nets={};
        t.state=m.state;
      }
      if(m.type==='reset'){t.levels={};t.pins={};t.clicks={};this.nets={};}
      if(m.type==='clickstate')t.clicks=m.state||{};
      if(m.type==='levels')t.levels=m.levels||{};
      if(m.type==='pins')t.pins=m.pins||{};
    }
    read(binding){
      if(!binding)return {text:'Click a copper pad to inspect its simulator signal.'};
      if(binding.status!=='mapped')return {text:({mechanical:'Mechanical hole; no electrical signal.',no_connect:'Intentionally unconnected pad; no simulator signal.',unmapped:'No verified simulator mapping for this pad.',stale:'Circuit changed since PCB import. Reimport to reconnect signals.',conflict:'PCB net maps to different simulator nets; signal unavailable.'})[binding.status]||'Signal unavailable.'};
      if(!this.connected)return {text:'Simulator disconnected; waiting for fresh telemetry.'};
      if(binding.unavailable)return {text:'Mapped · '+binding.unavailable};
      if(binding.owners?.length&&!binding.owners.some(key=>this.targets[key]?.state==='running'))return {text:'Simulator stopped; run firmware to see this signal.'};
      if(binding.telemetry){
        const source=binding.telemetry,t=this.targets[source.twin];
        if(t?.state!=='running')return {text:'Simulator stopped; run firmware to see this signal.'};
        const value=t.clicks[source.property];
        if(!word(value)||!Number.isInteger(source.bit)||source.bit<0||source.bit>31)return {text:'Mapped; waiting for peripheral model telemetry.'};
        const level=(value>>>source.bit)&1;
        return source.kind==='indicator_bit'?{text:`LED ${level?'ON':'OFF'} · peripheral model; pad voltage not modelled.`}:{text:`${level?'HIGH':'LOW'} · latched 74HC595 output · peripheral model`,level};
      }
      const ends=binding.endpoints||[],gpios=ends.map(gpio).filter(Boolean);
      if(gpios.length&&!gpios.some(p=>this.targets[p[1]]?.state==='running'))return {text:'Simulator stopped; run firmware to see this signal.'};
      const readings=[];
      for(const p of gpios){
        const t=this.targets[p[1]],group=p[2].toLowerCase(),bit=Number(p[3]);
        if(t?.state!=='running')continue;
        if(word(t.levels[group]))readings.push({level:(t.levels[group]>>>bit)&1,pad:`${p[1]}/P${p[2]}${p[3]}`,drive:t.pins[group]?.[bit]});
      }
      const levels=new Set(readings.map(r=>r.level));
      if(levels.size>1)return {text:'Conflicting GPIO samples on this net; inspect simulator wiring.'};
      const volts=ends.map(e=>this.nets[e]).find(v=>typeof v==='number'&&Number.isFinite(v));
      const first=readings[0],parts=[];
      if(first)parts.push(first.level?'HIGH':'LOW');
      if(volts!==undefined)parts.push(`${volts.toFixed(3)} V · ${this.solver} solver`);
      if(first)parts.push([...new Set(readings.map(r=>r.pad))].join(', '));
      if(first?.drive&&first.drive[0]+first.drive[1]>0)parts.push(`drive high ${(first.drive[0]*100).toFixed(1)}% of frame`);
      return {text:parts.join(' · ')||'Mapped; waiting for a simulator sample.',level:first?.level,volts};
    }
  }
  // Arrival-time observations, not reconstructed bus edges or simulated time.
  class History {
    constructor(windowMs=10000,limit=256){this.windowMs=windowMs;this.limit=limit;this.points=[];}
    clear(){this.points=[];}
    record(level,time){
      const value=level===0||level===1?level:null,last=this.points.at(-1);
      if(!Number.isFinite(time)||last&&time<last.time)return;
      if(!last||last.level!==value)this.points.push({time,level:value});
      while(this.points.length>1&&this.points[1].time<time-this.windowMs)this.points.shift();
      if(this.points.length>this.limit)this.points.splice(0,this.points.length-this.limit);
    }
    view(now){
      const start=now-this.windowMs,paths=[];let path=[],changes=0,previous=null;
      const x=t=>Math.max(0,Math.min(360,(t-start)/this.windowMs*360));
      const y=level=>level===1?10:38;
      for(const p of this.points){
        if(p.time>now)break;
        if(p.level===null){if(path.length){path.push([x(p.time),y(previous.level)]);paths.push(path);path=[];}previous=null;continue;}
        if(previous){path.push([x(p.time),y(previous.level)]);if(p.time>=start&&previous.level!==p.level)changes++;}
        path.push([x(p.time),y(p.level)]);previous=p;
      }
      if(path.length){path.push([360,y(previous.level)]);paths.push(path);}
      return {paths,changes};
    }
  }
  function navigation(binding,project){
    if(binding?.status!=='mapped')return {};
    const ends=new Set(binding.endpoints||[]),pins=project.components.flatMap(c=>c.pins);
    const members=new Set(pins.filter(p=>p.endpoints.some(e=>ends.has(e))).map(p=>p.id));
    const nets=project.nets.filter(n=>n.pins.some(p=>members.has(p))||n.rails.some(r=>ends.has('rail:'+r)));
    return {net:nets.length===1?nets[0].id:null,gpio:[...ends].find(e=>/^pin:[^/]+\/P[A-Z]\d+$/.test(e))};
  }
  return {Model,History,navigation,netBinding};
})();
if(typeof module!=='undefined')module.exports=PCBProbe;
