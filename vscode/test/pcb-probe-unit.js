'use strict';
const assert=require('node:assert/strict');
const {Model}=require('../../tools/pp_web/static/pcb-probe.js');
const model=new Model(),binding={status:'mapped',endpoints:['pin:b1/PA18','R1.a']};
model.message({type:'workspace',twins:[{key:'b1'}]});
assert.match(model.read(binding).text,/stopped/);
model.message({type:'status',twin:'b1',state:'running'});
assert.match(model.read(binding).text,/waiting/);
model.message({type:'levels',twin:'b2',levels:{a:1<<18}});
assert.equal(model.read(binding).level,undefined);
model.message({type:'levels',twin:'b1',levels:{a:1<<18}});
assert.equal(model.read(binding).level,1);
model.message({type:'benchstate',nets:{'R1.a':3.298},solver:'ngspice'});
assert.match(model.read(binding).text,/HIGH.*3.298 V.*ngspice/);
model.message({type:'levels',twin:'b1',levels:{a:0}});
assert.equal(model.read(binding).level,0);
model.message({type:'status',twin:'b1',state:'idle'});
assert.match(model.read(binding).text,/stopped/);
assert.equal(model.read(binding).volts,undefined);
model.message({type:'disconnected'});
assert.match(model.read(binding).text,/disconnected/);
model.message({type:'workspace',twins:[{key:'b1'}]});
model.message({type:'status',twin:'b1',state:'running'});
assert.equal(model.read(binding).level,undefined);
assert.equal(model.read(binding).volts,undefined);
assert.match(model.read({status:'stale'}).text,/Circuit changed/);
assert.match(model.read({status:'unmapped'}).text,/No verified/);
assert.match(model.read({status:'conflict'}).text,/different simulator nets/);
console.log('PCB probe telemetry: identity, live updates, stop/disconnect and stale-state checks passed');
const {History,navigation}=require('../../tools/pp_web/static/pcb-probe.js');
const history=new History(10000,256);
history.record(0,0);history.record(0,10);history.record(1,1000);history.record(0,2000);
assert.equal(history.points.length,3);
assert.equal(history.view(3000).changes,2);
assert.equal(history.view(3000).paths.length,1);
history.record(undefined,3000);history.record(1,4000);
assert.equal(history.view(5000).paths.length,2);
assert.equal(history.view(5000).changes,2); // Gap is not an observed edge.
history.record(0,-1);assert.equal(history.points.length,5); // Ignore time going backwards.
history.record(undefined,16000);
assert.equal(history.view(16000).changes,0);
const bounded=new History(10000,3);
for(let i=0;i<10;i++)bounded.record(i%2,i);
assert.equal(bounded.points.length,3);
history.clear();assert.deepEqual(history.view(20000).paths,[]);
const document={components:[{pins:[{id:'p',endpoints:['pin:b1/PA18','hole:b1/EXT1.16']}]}],nets:[{id:'n',pins:['p'],rails:[]}]};
assert.deepEqual(navigation(binding,document),{net:'n',gpio:'pin:b1/PA18'});
assert.deepEqual(navigation({status:'stale',endpoints:binding.endpoints},document),{});
document.nets.push({id:'other',pins:['p'],rails:[]});
assert.equal(navigation(binding,document).net,null);
console.log('PCB signal history: transitions, gaps, pruning, bounds and navigation checks passed');
const chip=new Model();chip.message({type:'workspace',twins:[{key:'b1'}]});
chip.message({type:'status',twin:'b1',state:'running'});
const output={status:'mapped',endpoints:['U3.15'],telemetry:{kind:'model_bit',twin:'b1',property:'ext2.outputs',bit:0}};
assert.match(chip.read(output).text,/waiting for peripheral/);
chip.message({type:'clickstate',twin:'b1',state:{'ext2.outputs':1}});
assert.equal(chip.read(output).level,1);
output.telemetry.bit=15;assert.equal(chip.read(output).level,0);
output.telemetry.kind='indicator_bit';assert.match(chip.read(output).text,/LED OFF.*pad voltage not modelled/);
assert.equal(chip.read(output).volts,undefined);
assert.match(chip.read({status:'mapped',unavailable:'Analog model unavailable.'}).text,/Analog model unavailable/);
assert.match(chip.read({status:'no_connect'}).text,/Intentionally unconnected/);
chip.message({type:'status',twin:'b1',state:'stopped'});assert.match(chip.read(output).text,/stopped/);
chip.message({type:'status',twin:'b1',state:'running'});assert.match(chip.read(output).text,/waiting/);
console.log('PCB peripheral output model and unavailable-voltage checks passed');
const snapshot=new Model();snapshot.message({type:'workspace',twins:[{key:'b1'}]});
snapshot.message({type:'benchstate',nets:{'rail:3V3':3.3},solver:'dc'});
snapshot.message({type:'status',twin:'b1',state:'running'});
assert.equal(snapshot.read({status:'mapped',endpoints:['rail:3V3']}).volts,3.3);

const {netBinding}=require('../../tools/pp_web/static/pcb-probe.js');
const graph={components:[{pins:[
  {id:'one',endpoints:['hole:b1/J5.29','pin:b1/PA27']},
  {id:'alias',endpoints:['hole:b1/J5.6','pin:b1/PA27']},
  {id:'other',endpoints:['pin:b2/PA27']},
  {id:'rail',endpoints:['hole:b1/J5.43','rail:3V3']},
  {id:'analog',endpoints:['U2.out']},
  {id:'shift',endpoints:['U3.15']},
  {id:'invalid',endpoints:['pin:b1/PA32']},
]}],nets:[
  {id:'gpio',name:'Anything',pins:['one','alias'],rails:[]},
  {id:'supply',name:'3V3',pins:['rail'],rails:['3V3']},
  {id:'no-model',name:'PA27',pins:['analog'],rails:[]},
  {id:'shift-out',name:'Shift',pins:['shift'],rails:[]},
  {id:'bad-bit',name:'PA32',pins:['invalid'],rails:[]},
],pcb_probe_bindings:{U3:{15:{status:'mapped',endpoints:['U3.15'],telemetry:{kind:'model_bit',twin:'b1',property:'ext2.outputs',bit:0}}}}};
const shared=netBinding(graph,'gpio');
assert.deepEqual(shared.endpoints,['hole:b1/J5.29','hole:b1/J5.6','pin:b1/PA27']);
assert.deepEqual(shared.owners,['b1']);
graph.nets[0].name='Different name';
assert.deepEqual(netBinding(graph,'gpio'),shared); // Display labels never create identities.
assert.equal(netBinding(graph,'missing'),null);
assert.match(netBinding(graph,'no-model').unavailable,/No digital or electrical/);
assert.match(netBinding(graph,'bad-bit').unavailable,/No digital or electrical/);
assert.equal(netBinding(graph,'shift-out').telemetry.property,'ext2.outputs');
graph.pcb_probe_bindings.U3[16]={status:'mapped',endpoints:['U3.15'],telemetry:{kind:'model_bit',twin:'b1',property:'ext2.outputs',bit:1}};
assert.match(netBinding(graph,'shift-out').unavailable,/Multiple peripheral models/);
delete graph.pcb_probe_bindings.U3[16];
graph.pcb_probe_bindings.U3[15].unavailable='Analog voltage unavailable.';
assert.equal(netBinding(graph,'shift-out').unavailable,'Analog voltage unavailable.');
graph.pcb_probe_bindings.U3[15].status='stale';
assert.equal(netBinding(graph,'shift-out').telemetry,undefined);

const live=new Model();
live.message({type:'workspace',twins:[{key:'b1',engine_running:'renode'},{key:'b2'}]});
assert.match(live.read(shared).text,/waiting for a simulator sample/);
live.message({type:'levels',twin:'b1',levels:{a:1<<27}});
assert.equal(live.read(shared).level,1); // An already-running workspace needs no later status event.
for(const value of [undefined,null,NaN,Infinity,1.25,2**32,'0']){
  live.message({type:'levels',twin:'b1',levels:{a:value}});
  assert.equal(live.read(shared).level,undefined); // Missing/malformed telemetry must not invent LOW.
}
live.message({type:'levels',twin:'b1',levels:{a:-2147483648}});
assert.equal(live.read({status:'mapped',endpoints:['pin:b1/PA31']}).level,1);
assert.equal(live.read({status:'mapped',endpoints:['pin:b1/PA32']}).level,undefined);
live.message({type:'benchstate',nets:{'rail:3V3':3.3}});
assert.equal(live.read(netBinding(graph,'supply')).volts,3.3);
live.message({type:'status',twin:'b1',state:'idle'});
live.message({type:'benchstate',nets:{'rail:3V3':3.3}}); // A late solver frame is not fresh board telemetry.
assert.match(live.read(netBinding(graph,'supply')).text,/stopped/);
assert.equal(live.read(netBinding(graph,'supply')).volts,undefined);
live.message({type:'workspace',twins:[{key:'b1',engine_running:'renode'},{key:'b2',engine_running:'renode'}]});
assert.equal(live.read(shared).level,undefined); // Reconnect clears the previous samples.
assert.equal(live.read(netBinding(graph,'supply')).volts,undefined);
live.message({type:'levels',twin:'b1',levels:{a:1<<27}});
live.message({type:'levels',twin:'b2',levels:{a:0}});
assert.match(live.read({...shared,endpoints:[...shared.endpoints,'pin:b2/PA27']}).text,/Conflicting GPIO/);
live.message({type:'reset',twin:'b1'});
assert.equal(live.read(shared).level,undefined);
live.message({type:'disconnected'});
assert.match(live.read(shared).text,/disconnected/);
assert.equal(live.read(shared).volts,undefined);
graph.components.push({solver_terminals:['b'],pins:[{id:'resistor',number:'b',endpoints:['R1.b']}]});
graph.nets.push({id:'divider',name:'Divider midpoint',pins:['resistor'],rails:[]});
const divider=netBinding(graph,'divider');
assert.equal(divider.unavailable,undefined);
live.message({type:'workspace',twins:[]});
assert.equal(live.read(divider).volts,undefined); // A declared solver capability is not a voltage sample.
live.message({type:'benchstate',nets:{'R1.b':1.65},solver:'dc'});
assert.equal(live.read(divider).volts,1.65);
assert.equal(live.read(divider).level,undefined); // Analog voltage does not invent a digital threshold.
graph.pcb_probe_bindings.U4={1:{status:'mapped',endpoints:['R1.b'],unavailable:'Unsupported amplifier output.'}};
assert.equal(netBinding(graph,'divider').unavailable,'Unsupported amplifier output.');
console.log('Shared net probes: graph identity, aliases, model coverage, running reconnect, invalid samples and late stopped frames passed');
