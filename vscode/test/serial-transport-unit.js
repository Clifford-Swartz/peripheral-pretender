/* Production transport parsing and bound enforcement; no physical port opens. */
'use strict';
const assert=require('node:assert/strict'),Module=require('node:module'),cp=require('node:child_process'),{EventEmitter}=require('node:events'),{PassThrough}=require('node:stream');
const originalLoad=Module._load;
Module._load=function(id,...args){return id==='vscode'?{workspace:{getConfiguration:()=>({get:(_key,fallback)=>fallback})}}:originalLoad.call(this,id,...args);};
const {startSerialCapture}=require('../out/agent/serial-capture');Module._load=originalLoad;
async function main(){
 const originalSpawn=cp.spawn;let spawns=0,killed=0,closed=0;
 cp.spawn=()=>{
  spawns++;const child=new EventEmitter();child.stdin=new PassThrough();child.stdout=new PassThrough();child.stderr=new PassThrough();child.exitCode=null;
  let ended=false;const close=()=>{if(!ended){ended=true;closed++;child.exitCode=0;child.emit('close',0);}};
  child.kill=()=>{killed++;setImmediate(close);return true;};
  let configured=false;child.stdin.on('data',()=>setImmediate(()=>{
   if(!configured){configured=true;child.stdout.write(JSON.stringify({event:'ready',port:'fixture-only',usb_serial:'dedicated'})+'\n');}
   else{const raw=Buffer.alloc(80000),text=raw.toString(),result={event:'result',text,raw_base64:raw.toString('base64'),bytes:raw.length,reason:'complete',duration_ms:1};
    child.stdout.write(JSON.stringify(result)+'\n');setImmediate(close);}
  }));return child;
 };
 const base={usb_serial:'dedicated',baud:115200,timeout_ms:1000,completion_line:'DONE',expected_lines:[],forbidden_lines:[]};
 try{
  let handle=startSerialCapture({...base,max_bytes:131072},new AbortController().signal);await handle.ready;handle.start();const result=await handle.result;
  assert.equal(result.bytes,80000);assert(Buffer.from(result.raw_base64,'base64').equals(Buffer.alloc(80000)));await handle.stop();assert.equal(closed,1);
  handle=startSerialCapture(base,new AbortController().signal);await handle.ready;handle.start();await assert.rejects(handle.result,/exceeded its limit/);await handle.stop();assert.equal(closed,2);
  const beforeInvalid=spawns;for(const max_bytes of [null,true,0,1023,262145,'131072',1.5])assert.throws(()=>startSerialCapture({...base,max_bytes},new AbortController().signal),/max_bytes/);
  assert.equal(spawns,beforeInvalid);assert(killed>=1);
  console.log('PASS: explicit larger UART evidence, unchanged default bound, overflow cleanup and pre-spawn validation.');
 }finally{cp.spawn=originalSpawn;}
}
main().catch(e=>{console.error(e);process.exitCode=1;});
