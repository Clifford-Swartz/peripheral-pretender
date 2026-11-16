/* Process exit and late timer ownership, without a user engine. */
'use strict';
const assert=require('node:assert/strict'),Module=require('node:module'),{EventEmitter}=require('node:events');
let legacy=[];const original=Module._load;
Module._load=function(id,...rest){return id==='child_process'?{execFile:(...args)=>legacy.push(args)}:original.call(this,id,...rest);};
const {observeEngineExit,stopEngineProcess}=require('../out/engine-lifecycle');Module._load=original;
async function run(){
 let ticks=0,kills=0,exits=0;const child=new EventEmitter();Object.assign(child,{pid:12345,exitCode:null,signalCode:null,kill(){kills++;}});
 const owned={proc:child,guarded:true,poll:setInterval(()=>ticks++,2)};
 observeEngineExit(owned,()=>exits++);await new Promise(r=>setTimeout(r,12));assert(ticks>0);
 child.exitCode=1;child.emit('exit',1);const stoppedTicks=ticks;
 await new Promise(r=>setTimeout(r,12));assert.equal(ticks,stoppedTicks);assert(owned.closed);assert.equal(exits,1);
 stopEngineProcess(owned);assert.equal(kills,0);
 const live={proc:{...child,exitCode:null,signalCode:null,kill(){kills++;}},guarded:true};stopEngineProcess(live);assert.equal(kills,1);
 stopEngineProcess({});assert.equal(kills,1);
 if(process.platform==='win32'){stopEngineProcess({proc:{pid:23456,exitCode:null,signalCode:null}});assert.equal(legacy.length,1);assert.deepEqual(legacy[0][1],['/T','/F','/PID','23456']);}
 console.log('PASS: exited-engine polling is cleared, dead/adopted engines are preserved, guarded stop uses its owned handle and older checkout cleanup is asynchronous.');
}
run().catch(e=>{console.error(e);process.exitCode=1;});
