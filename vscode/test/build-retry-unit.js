'use strict';
const assert=require('node:assert/strict'),http=require('node:http');
const {runAgenticQuery}=require('../out/agent/loop');
async function run(){
 let step=0,builds=0,saves=0;const events=[];
 const names=['mcp__mplab__mplab_build_project','mcp__mplab__mplab_build_project','workspace_save_file','mcp__mplab__mplab_build_project','workspace_save_file','mcp__mplab__mplab_build_project'];
 const server=http.createServer(async(req,res)=>{let raw='';for await(const c of req)raw+=c;const body=JSON.parse(raw);
  if(step===2||step===4)assert(body.messages.at(-1).content.includes('already called'));
  const name=names[step],delta=name?{tool_calls:[{index:0,id:'retry-'+step,type:'function',function:{name,arguments:'{}'}}]}:{content:'Build retry verified.'};
  res.writeHead(200,{'content-type':'text/event-stream'});res.end('data: '+JSON.stringify({choices:[{delta,finish_reason:name?'tool_calls':'stop'}]})+'\n\ndata: [DONE]\n\n');step++;
 });
 await new Promise(r=>server.listen(0,'127.0.0.1',r));
 try{
  await runAgenticQuery({url:`http://127.0.0.1:${server.address().port}/chat/completions`,headers:{},model:'fixture',messages:[],tools:names.filter((n,i)=>names.indexOf(n)===i).map(name=>({server:'fixture',name,qualifiedName:name,description:'fixture',inputSchema:{type:'object'}})),send:e=>events.push(e),callTool:async name=>{
   if(name==='workspace_save_file')return {text:JSON.stringify({saved:true,changed:++saves===2}),isError:false};
   builds++;return {text:builds===1?'compile error':'SUCCESS',isError:builds===1};
  }});
  assert.equal(builds,2);assert.equal(saves,2);assert.equal(step,7);assert(!events.some(e=>e.type==='error'));
  console.log('PASS: repeated failed builds stay blocked after a no-op save; a successfully saved edit permits rebuilding.');
 }finally{server.closeAllConnections();await new Promise(r=>server.close(r));}
}
run().catch(e=>{console.error(e);process.exitCode=1;});
