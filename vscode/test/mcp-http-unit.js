'use strict';
const assert=require('node:assert/strict'),http=require('node:http');
const {McpManager}=require('../out/mcp/manager');
const {LocalMcpHttp}=require('../out/mcp/http');
async function run(){
 for(const url of ['https://localhost/mcp','http://example.com/mcp','http://user:pass@localhost/mcp'])assert.throws(()=>new LocalMcpHttp(url),/local/);
 let calls=0,initialized=false,sessionSeen=false;
 const server=http.createServer(async(req,res)=>{
  let body='';for await(const c of req)body+=c;const m=JSON.parse(body);
  if(m.method==='notifications/initialized'){initialized=true;res.writeHead(202);res.end();return;}
  if(m.method!=='initialize')sessionSeen=req.headers['mcp-session-id']==='fixture-session';
  let result;
  if(m.method==='initialize'){res.setHeader('mcp-session-id','fixture-session');result={protocolVersion:'2025-03-26',capabilities:{tools:{}}};}
  if(m.method==='tools/list')result={tools:[{name:'mplab_project_info',inputSchema:{type:'object'}}]};
  if(m.method==='tools/call'){
   calls++;res.writeHead(200,{'content-type':'text/event-stream'});
   res.write(': heartbeat\r\n\r\ndata: '+JSON.stringify({jsonrpc:'2.0',method:'notifications/message',params:{}})+'\r\n\r\n');
   const data='data: '+JSON.stringify({jsonrpc:'2.0',id:m.id,result:{content:[{type:'text',text:'project fixture'}]}})+'\r\n\r\n';
   res.write(data.slice(0,21));setTimeout(()=>res.end(data.slice(21)),5);return;
  }
  res.writeHead(200,{'content-type':'application/json'});res.end(JSON.stringify({jsonrpc:'2.0',id:m.id,result}));
 });
 await new Promise(r=>server.listen(0,'127.0.0.1',r));const url=`http://127.0.0.1:${server.address().port}/mcp`;
 const manager=new McpManager();
 try{
  await manager.reload({mplab:{url}});
  for(let i=0;i<100&&manager.status()[0].status==='connecting';i++)await new Promise(r=>setTimeout(r,10));
  assert.equal(manager.status()[0].status,'ready');assert(initialized&&sessionSeen);
  const tool=manager.getTools()[0];assert.equal(tool.qualifiedName,'mcp__mplab__mplab_project_info');
  assert.deepEqual(await manager.callTool(tool.qualifiedName,{}),{text:'project fixture',isError:false});assert.equal(calls,1);
  const client=new LocalMcpHttp(url);client.stop();await assert.rejects(client.request('tools/list',{}),/stopped/);
 }finally{manager.stopAll();await new Promise(r=>server.close(r));}
 // Cancellation must abort a pending stream rather than leave a request alive.
 const hanging=http.createServer((_req,res)=>{res.writeHead(200,{'content-type':'text/event-stream'});res.write(': waiting\n\n');});
 await new Promise(r=>hanging.listen(0,'127.0.0.1',r));
 const client=new LocalMcpHttp(`http://127.0.0.1:${hanging.address().port}/mcp`);
 try{await assert.rejects(client.request('tools/list',{},25),/timed out|abort/i);}finally{client.stop();hanging.closeAllConnections();await new Promise(r=>hanging.close(r));}
 console.log('PASS: local HTTP MCP initialization, session headers, JSON/SSE discovery and calls, split events, cancellation and endpoint boundaries.');
}
run().catch(e=>{console.error(e);process.exitCode=1;});
