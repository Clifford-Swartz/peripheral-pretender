// Exercise the built-in chat loop and MCP client with a deterministic provider.
// No external model, credentials or API calls. Engine must be an isolated native PCB fixture.
'use strict';
const assert=require('node:assert/strict');
const http=require('node:http');
const path=require('node:path');
const {McpManager}=require('../out/mcp/manager');
const {runAgenticQuery}=require('../out/agent/loop');

async function run(engine,python){
  const root=path.resolve(__dirname,'../..'),manager=new McpManager(()=>{});
  let step=0,lastBoard,original,history;
  const events=[];
  const server=http.createServer(async(req,res)=>{
    try{
      let raw='';for await(const chunk of req)raw+=chunk;
      const body=JSON.parse(raw),previous=body.messages.at(-1);
      if(step>0){assert.equal(previous.role,'tool');assert(!previous.content.startsWith('Tool error:'),previous.content);}
      const value=step>0?JSON.parse(previous.content):null;
      let name,args;
      if(step===0){name='pcb_board';args={component:'U1',limit:1};}
      if(step===1){lastBoard=value;original=value.component.at_mm;name='pcb_place';args={component:'U1',x_mm:original[0]+.5,y_mm:original[1],expected_session:value.pcb.session,expected_revision:value.pcb.revision};}
      if(step===2){assert.equal(value.pcb.revision,lastBoard.pcb.revision+1);name='pcb_history';args={action:'undo',expected_session:value.pcb.session,expected_revision:value.pcb.revision};}
      if(step===3){name='pcb_routes';args={net:'PA19',limit:1};}
      if(step===4){assert(value.routes.total>0);name='pcb_connectivity';args={net:'PA19'};}
      if(step===5){assert.equal(value.islands.total,1);name='pcb_pad_probe';args={component:'DS1',pad:'14'};}
      if(step===6){assert.equal(typeof value.sample.available,'boolean');}
      res.writeHead(200,{'Content-Type':'text/event-stream'});
      const delta=name?{tool_calls:[{index:0,id:'native-'+step,type:'function',function:{name:'mcp__pretender__'+name,arguments:JSON.stringify(args)}}]}:{content:'Inspected native copper and signal state; the footprint move was undone.'};
      res.end('data: '+JSON.stringify({choices:[{delta,finish_reason:name?'tool_calls':'stop'}]})+'\n\ndata: [DONE]\n\n');step++;
    }catch(error){res.writeHead(500);res.end(String(error.stack));}
  });
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
  try{
    await manager.reload({pretender:{command:python,args:['-c',`import sys,runpy;sys.path.insert(0,${JSON.stringify(root)});runpy.run_module('tools.pp_mcp',run_name='__main__')`],env:{PP_BENCH_URL:engine}}});
    for(let i=0;i<200&&manager.status()[0]?.status==='connecting';i++)await new Promise(resolve=>setTimeout(resolve,100));
    assert.equal(manager.status()[0]?.status,'ready');
    const tools=manager.getTools();
    assert(tools.some(t=>t.name==='pcb_pad_probe'));
    await runAgenticQuery({url:`http://127.0.0.1:${server.address().port}/chat/completions`,headers:{'Content-Type':'application/json'},
      model:'deterministic-test',messages:[{role:'user',content:'Inspect the native board, move U1 slightly, undo, and inspect its clock path and pad signal.'}],tools,
      permit:()=> 'allow',callTool:(name,args)=>manager.callTool(name,args),send:event=>events.push(event),onHistory:value=>history=value});
    assert.equal(step,7);assert(!events.some(e=>e.type==='error'||e.type==='tool_result'&&e.is_error),JSON.stringify(events));
    assert.equal(history.at(-1).role,'assistant');
    const restored=JSON.parse((await manager.callTool('mcp__pretender__pcb_board',{component:'U1',limit:1})).text);
    assert.deepEqual(restored.component.at_mm,original);
    console.log('PASS: built-in chat loop -> MCP -> native Rust edits/undo -> copper islands -> pad snapshot. Deterministic provider; no external LLM.');
  }finally{manager.stopAll();server.closeAllConnections();await new Promise(resolve=>server.close(resolve));}
}
if(require.main===module)run(process.argv[2],process.argv[3]).catch(error=>{console.error(error);process.exitCode=1;});
module.exports={run};
