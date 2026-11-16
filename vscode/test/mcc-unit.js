'use strict';
const assert=require('node:assert/strict');
const {callMcc}=require('../out/agent/mcc');
(async()=>{
 const name='mcp__mplab__mcc_symbol_values',args={action:'set',component:'core',symbols:['PIN_1_DIR=Out']};let calls=[];
 const call=async(n,a)=>{calls.push(a);return {text:a.action==='set'?'SET PIN_1_DIR = Out':'Symbol: PIN_1_DIR\nValue: {"moduleId":"core","symbolId":"PIN_1_DIR","value":"Out"}\nSuccess: true\nMessage: Success\n',isError:false};};
 const result=await callMcc(name,args,call);assert(!result.isError);assert(JSON.parse(result.text).verified);assert.equal(calls.length,2);assert.deepEqual(calls[1],{action:'get',component:'core',symbols:['PIN_1_DIR']});
 const mismatch=await callMcc(name,args,async(_n,a)=>({text:a.action==='set'?'SET':'Symbol: PIN_1_DIR\nValue: In\nSuccess: true\n',isError:false}));assert(mismatch.isError);assert.equal(JSON.parse(mismatch.text).verified,false);
 const unavailable=await callMcc(name,args,async(_n,a)=>({text:'backend unavailable',isError:a.action==='get'}));assert(unavailable.isError);
 const generation=await callMcc('mcp__mplab__mcc_generate_code',{},async()=>({text:'{"status":"Generation invoked."}',isError:false}));assert.equal(JSON.parse(generation.text).completed,false);assert.equal(JSON.parse(generation.text).status,'REQUESTED');
 let count=0;const failure=await callMcc(name,args,async()=>{count++;return{text:'rejected',isError:true};});assert(failure.isError);assert.equal(count,1);
 console.log('PASS: MCC writes require matching symbol readback; failures stay errors; generation invocation is never reported as completion.');
})().catch(e=>{console.error(e);process.exitCode=1;});
