'use strict';
const assert=require('node:assert/strict'),{TargetBreakpoints}=require('../out/agent/target-breakpoints');
async function run(){
 const set=new TargetBreakpoints(),packets=[];let seq=0,fail=false,hold;
 const send=async(command,args)=>{
  const message={type:'request',seq:++seq,command,arguments:structuredClone(args)};set.onRequest(message);set.onRequest(message);
  assert(!('_ppTargetBreakpoint' in message.arguments));packets.push(message);
  const reply=()=>{const response={type:'response',request_seq:message.seq,success:!fail,body:{breakpoints:message.arguments.breakpoints.map((_,i)=>({id:i+100,verified:true}))},...fail?{message:'comparator unavailable'}:{}};set.onResponse(response);set.onResponse(response);if(fail)throw Error(response.message);return response.body;};
  if(hold)return new Promise(resolve=>{hold=()=>resolve(reply());});return reply();
 };
 const native=(command,rows)=>{
  const request={type:'request',seq:++seq,command,arguments:{breakpoints:structuredClone(rows)}};set.onRequest(request);set.onRequest(request);return request;
 };
 const answer=request=>{const response={type:'response',success:true,request_seq:request.seq,body:{breakpoints:request.arguments.breakpoints.map((_,i)=>({id:i+200,verified:true}))}};set.onResponse(response);set.onResponse(response);return response;};
 const human={instructionReference:'0x100',offset:0,condition:'human_condition'};answer(native('setInstructionBreakpoints',[human]));
 const own=await set.add('instruction',{instructionReference:'0x104'},'test instruction',send);assert(own.binding.verified);assert(!set.blocked());
 assert.deepEqual(packets.at(-1).arguments.breakpoints,[human,{instructionReference:'0x104',offset:0}]);
 const edited=native('setInstructionBreakpoints',[human,{instructionReference:'0x108'}]);assert.equal(edited.arguments.breakpoints.length,3);
 assert.equal(answer(edited).body.breakpoints.length,2,'Native UI sees only its own requested binding count');assert(set.rows()[0].binding.verified);
 await set.change(own.id,undefined,send);assert.deepEqual(packets.at(-1).arguments.breakpoints,[human,{instructionReference:'0x108',offset:0}]);assert(!set.blocked());
 const conflict=await set.add('instruction',{instructionReference:'0x100',condition:'different'},'conflict',send);assert(!conflict.binding.verified);assert.match(conflict.binding.message,/different settings/);assert(set.blocked());
 assert.deepEqual(packets.at(-1).arguments.breakpoints,[human,{instructionReference:'0x108',offset:0}]);await set.change(conflict.id,false,send);assert(!set.blocked());
 const stale1=native('setInstructionBreakpoints',[human]),stale2=native('setInstructionBreakpoints',[human]);answer(stale1);assert(!set.synchronization().find(g=>g.kind==='instruction').synchronized);answer(stale2);assert(!set.blocked());
 const humanData={dataId:'global:debug_value',accessType:'write'};answer(native('setDataBreakpoints',[humanData]));
 const data=await set.add('data',humanData,'shared watchpoint',send);assert.equal(packets.at(-1).arguments.breakpoints.length,1,'Identical manual and owned watchpoints share one binding');assert(data.binding.verified);
 fail=true;await assert.rejects(()=>set.change(data.id,undefined,send),/comparator unavailable/);assert(set.blocked(),'A failed removal cannot be considered synchronized');
 fail=false;await set.sync(send);assert(!set.blocked());assert.deepEqual(packets.at(-1).arguments.breakpoints,[humanData]);
 hold=true;const adding=set.add('data',{dataId:'second',accessType:'write'},'pending',send);while(typeof hold!=='function')await new Promise(r=>setImmediate(r));
 const concurrent=native('setDataBreakpoints',[humanData,{dataId:'third',accessType:'read'}]);hold();hold=undefined;await adding;
 assert(set.blocked(),'An old owned response cannot verify a newer manual request');const final=answer(concurrent);assert.equal(final.body.breakpoints.length,2);assert(!set.blocked());
 const active=set.rows().find(e=>e.kind==='data');set.onEvent({type:'event',event:'breakpoint',body:{reason:'removed',breakpoint:{id:active.binding.id,verified:true}}});assert(set.blocked());await set.sync(send);assert(!set.blocked());
 console.log('PASS: target breakpoint ownership, native list preservation, duplicate trackers, conflicting locations, stale responses, failed removal recovery and concurrent manual updates.');
}
run().catch(e=>{console.error(e);process.exitCode=1;});
