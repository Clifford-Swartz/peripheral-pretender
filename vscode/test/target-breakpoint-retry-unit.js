'use strict';
const assert=require('node:assert/strict'),http=require('node:http'),{runAgenticQuery}=require('../out/agent/loop');
async function scenario(write,args,error,read,results){
 const events=[],calls=[{name:write,args},...results.flatMap((_,i)=>[{name:read,args:{session_id:args.session_id,stop_id:args.stop_id,index:i}},{name:write,args}])];let index=0,writes=0;
 const server=http.createServer(async(req,res)=>{for await(const _ of req){}const call=calls[index++],delta=call?{tool_calls:[{index:0,id:String(index),type:'function',function:{name:call.name,arguments:JSON.stringify(call.args)}}]}:{content:'Done.'};res.writeHead(200,{'content-type':'text/event-stream'});res.end('data: '+JSON.stringify({choices:[{delta,finish_reason:call?'tool_calls':'stop'}]})+'\n\ndata: [DONE]\n\n');});
 await new Promise(r=>server.listen(0,'127.0.0.1',r));
 try{
  await runAgenticQuery({url:`http://127.0.0.1:${server.address().port}/chat/completions`,headers:{},model:'fixture',messages:[],tools:[write,read].map(name=>({server:'fixture',name,qualifiedName:name,description:'fixture',inputSchema:{type:'object'}})),send:e=>events.push(e),callTool:async(name,a)=>{
   if(name===write){writes++;return writes===1?{isError:true,text:error}:{isError:false,text:'{"id":"verified-after-actual-readback"}'};}
   return {isError:false,text:JSON.stringify(results[a.index])};
  }});
  assert.equal(writes,2);assert.equal(events.filter(e=>e.type==='tool_result'&&e.content.includes('already called')).length,results.length-1);assert(!events.some(e=>e.type==='error'));
 }finally{server.closeAllConnections();await new Promise(r=>server.close(r));}
}
async function run(){
 await scenario('workspace_debug_add_instruction_breakpoint',{session_id:'owned',stop_id:3,instruction_reference:'0x100'},'Disassemble this instruction at the current stop before adding a breakpoint.','workspace_debug_disassemble',[
  {instructions:[{address:'0x102'}]},{instructions:[{address:'0x100',presentationHint:'invalid'}]},{instructions:[{address:'0x100',instruction:'nop'}]}
 ]);
 await scenario('workspace_debug_add_data_breakpoint',{session_id:'owned',stop_id:3,data_id:'RAM:4',access_type:'write'},'Read data_breakpoint_info at this stop before adding its data_id.','workspace_debug_data_breakpoint_info',[
  {supported:true,data_id:'RAM:8'},{supported:false,data_id:'RAM:4'},{supported:true,data_id:'RAM:4'}
 ]);
 console.log('PASS: breakpoint inspection retries require the matching valid instruction or supported data ID; unrelated and unsupported observations stay blocked.');
}
run().catch(e=>{console.error(e);process.exitCode=1;});
