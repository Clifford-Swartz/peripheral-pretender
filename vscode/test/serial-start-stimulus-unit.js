/* A late stimulus is explicit, bounded, and never emitted before arming. */
'use strict';
const assert=require('node:assert/strict'),Module=require('node:module'),cp=require('node:child_process'),{EventEmitter}=require('node:events'),{PassThrough}=require('node:stream');
const original=Module._load;Module._load=function(id,...args){return id==='vscode'?{workspace:{getConfiguration:()=>({get:(_k,f)=>f})}}:original.call(this,id,...args);};
const {startSerialCapture}=require('../out/agent/serial-capture');Module._load=original;
async function main(){
 const spawn=cp.spawn,frames=[];
 cp.spawn=()=>{
  const child=new EventEmitter();child.stdin=new PassThrough();child.stdout=new PassThrough();child.stderr=new PassThrough();child.exitCode=null;
  child.kill=()=>{child.exitCode=0;setImmediate(()=>child.emit('close',0));return true;};
  let configured=false;child.stdin.on('data',data=>{frames.push(data.toString());setImmediate(()=>{
   if(!configured){configured=true;child.stdout.write(JSON.stringify({event:'ready',port:'FAKE',usb_serial:'dedicated'})+'\n');}
   else{child.stdout.write(JSON.stringify({event:'result',text:'DONE\n',reason:'complete',bytes:5,duration_ms:1})+'\n');child.kill();}
  });});return child;
 };
 try{
  const cfg={usb_serial:'dedicated',baud:115200,timeout_ms:1000,completion_line:'DONE',expected_lines:[],forbidden_lines:[]};
  const h=startSerialCapture(cfg,new AbortController().signal);await h.ready;assert.equal(frames.length,1);
  for(const bad of [Buffer.alloc(0),Buffer.alloc(1025),'text'])assert.throws(()=>h.start(bad),/1\.\.1024/);
  assert.equal(frames.length,1);h.start(Buffer.from('fresh\n'));await h.result;await h.stop();
  const request=JSON.parse(frames[1]);assert.deepEqual(request,{command:'start',write_base64:Buffer.from('fresh\n').toString('base64')});
  const legacy=startSerialCapture(cfg,new AbortController().signal);await legacy.ready;legacy.start();await legacy.result;await legacy.stop();assert.equal(frames.at(-1),'start\n');
  console.log('PASS: no early writes, invalid stimulus refusal, explicit canonical frame and unchanged legacy start.');
 }finally{cp.spawn=spawn;}
}
main().catch(e=>{console.error(e);process.exitCode=1;});
