'use strict';
const assert=require('node:assert/strict'),Module=require('node:module'),http=require('node:http');
let url,activations=0;const events=[];
const vscode={workspace:{getConfiguration:()=>({get:(key,fallback)=>key==='agent.mplab.url'?url:fallback}),workspaceFolders:[]},extensions:{getExtension:()=>({activate:async()=>{activations++;}})},tasks:{onDidEndTask:()=>({dispose(){}}),onDidEndTaskProcess:()=>({dispose(){}})}};
vscode.debug={registerDebugAdapterTrackerFactory:()=>({dispose(){}}),onDidStartDebugSession:()=>({dispose(){}}),onDidTerminateDebugSession:()=>({dispose(){}})};
const original=Module._load;Module._load=function(id,...rest){return id==='vscode'?vscode:original.call(this,id,...rest);};
const {AgentChat}=require('../out/chat');Module._load=original;
async function run(){
 const server=http.createServer(async(req,res)=>{let body='';for await(const c of req)body+=c;const m=JSON.parse(body);
  if(!m.id){res.writeHead(202);res.end();return;}
  const result=m.method==='initialize'?{protocolVersion:'2025-03-26'}:{tools:[{name:'mplab_project_info',inputSchema:{type:'object'}}]};
  res.writeHead(200,{'content-type':'application/json'});res.end(JSON.stringify({jsonrpc:'2.0',id:m.id,result}));
 });
 await new Promise(r=>server.listen(0,'127.0.0.1',r));url=`http://127.0.0.1:${server.address().port}/mcp`;
 const benchUrl=url;
 const chat=new AgentChat({workspaceState:{get:(_,d)=>d}},{log(){},server:async()=>({url:benchUrl})});chat.emit=e=>events.push(e);
 try{
  const tools=await chat.connect(123,new AbortController().signal);
  assert.equal(activations,1);assert(tools.some(t=>t.server==='pretender'));assert(tools.some(t=>t.server==='mplab'));
  assert(events.some(e=>/Connected 1 MPLAB tools/.test(e.text)));
  assert.equal(await chat.permit({server:'mplab',name:'mplab_project_info'},{},false),'allow');
  assert.equal(await chat.permit({server:'mplab',name:'mcc_symbol_values'},{action:'get'},false),'allow');
  assert.equal(await chat.permit({server:'mplab',name:'mplab_build_project'},{},true),'allow');
  let programmingResolved=false;
  const pending=chat.permit({server:'mplab',name:'mplab_program_device'},{project_name:'fixture'},true).then(v=>{programmingResolved=true;return v;});
  await new Promise(r=>setImmediate(r));assert(!programmingResolved,'Allow changes cannot approve physical programming');
  const prompt=events.at(-1);assert.equal(prompt.type,'permission');assert.equal(prompt.name,'mplab_program_device');
  await chat.receive({type:'permission',id:prompt.id,allow:false});assert.equal(await pending,'deny');
  let hardwareResolved=false;
  const hardware=chat.permit({server:'workspace',name:'debug_start_hardware',qualifiedName:'workspace_debug_start_hardware'},{device:'AVR64EA48'},true).then(v=>{hardwareResolved=true;return v;});
  await new Promise(r=>setImmediate(r));assert(!hardwareResolved,'Allow changes cannot approve physical debug launch');
  const hardwarePrompt=events.at(-1);assert.equal(hardwarePrompt.name,'debug_start_hardware');
  await chat.receive({type:'permission',id:hardwarePrompt.id,allow:true});assert.equal(await hardware,'allow');
  const preview=chat.files.firmwareApproval;chat.files.firmwareApproval=async()=>({plan_id:'approved',program:'fixture.elf',target:{serial:'exact-board'},serial:{completion_line:'DONE'}});
  let verified=false;const verification=chat.permit({server:'workspace',name:'firmware_verify',qualifiedName:'workspace_firmware_verify'},{plan_id:'approved'},true).then(value=>{verified=true;return value;});
  await new Promise(r=>setImmediate(r));assert(!verified,'Allow changes cannot approve a whole physical verification run');
  const verifyPrompt=events.at(-1);assert.equal(verifyPrompt.args.target.serial,'exact-board');assert.equal(verifyPrompt.args.program,'fixture.elf');
  await chat.receive({type:'permission',id:verifyPrompt.id,allow:true});assert.equal(await verification,'allow');chat.files.firmwareApproval=preview;
  assert.equal(await chat.permit({server:'workspace',name:'firmware_suite_plan',qualifiedName:'workspace_firmware_suite_plan'},{},false),'allow');
  const suiteApproval=chat.files.firmwareSuiteApproval;
  chat.files.firmwareSuiteApproval=async()=>({plan_id:'matrix',target:{serial:'exact-board'},cases:[{id:'tc',program:'tc.elf'},{id:'adc',program:'adc.elf'}],gaps:[{kind:'fixture'}]});
  let suiteResolved=false;
  const suiteRun=chat.permit({server:'workspace',name:'firmware_suite_verify',qualifiedName:'workspace_firmware_suite_verify'},{plan_id:'matrix'},true).then(v=>{suiteResolved=true;return v;});
  await new Promise(r=>setImmediate(r));assert(!suiteResolved,'Allow changes cannot approve matrix programming');
  const matrixPrompt=events.at(-1);assert.equal(matrixPrompt.args.target.serial,'exact-board');assert.equal(matrixPrompt.args.cases.length,2);assert.equal(matrixPrompt.args.gaps.length,1);
  await chat.receive({type:'permission',id:matrixPrompt.id,allow:true});assert.equal(await suiteRun,'allow');chat.files.firmwareSuiteApproval=suiteApproval;
  const setupApproval=chat.files.firmwareSetupApproval;chat.files.firmwareSetupApproval=()=>({setup_id:'reviewed',config_path:'.pp/firmware-test.json',recipe:{target:{serial:'exact-board'},serial:{completion_line:'DONE'}}});
  const setup=chat.permit({server:'workspace',name:'firmware_setup_apply',qualifiedName:'workspace_firmware_setup_apply'},{setup_id:'reviewed'},false);
  await new Promise(r=>setImmediate(r));const setupPrompt=events.at(-1);assert.equal(setupPrompt.args.recipe.target.serial,'exact-board');assert.equal(setupPrompt.args.config_path,'.pp/firmware-test.json');
  await chat.receive({type:'permission',id:setupPrompt.id,allow:true});assert.equal(await setup,'allow');chat.files.firmwareSetupApproval=setupApproval;
  // Optional vendor failure must not disable the bench tools.
  url='http://127.0.0.1:1/mcp';const remaining=await chat.connect(123,new AbortController().signal);
  assert(remaining.some(t=>t.server==='pretender'));assert(!remaining.some(t=>t.server==='mplab'));
  assert(events.some(e=>/MPLAB tools unavailable/.test(e.text)));
  const originalCall=chat.files.call.bind(chat.files);let opened;
  chat.files.call=async(name,args)=>{opened={name,args};return {text:'{}',isError:false};};
  await chat.receive({type:'open-diagnostic',path:'fixture/main.c',line:9});
  assert.deepEqual(opened,{name:'workspace_open_file',args:{path:'fixture/main.c',line:9}});
  await assert.rejects(chat.receive({type:'open-diagnostic',path:'fixture/main.c',line:0}),/Invalid diagnostic/);
  chat.files.call=async()=>({text:'That file is outside the open project folders.',isError:true});
  await assert.rejects(chat.receive({type:'open-diagnostic',path:'outside/main.c',line:1}),/outside/);
  chat.files.call=originalCall;
 }finally{chat.dispose();server.closeAllConnections();await new Promise(r=>server.close(r));}
 console.log('PASS: chat activates/discovers MPLAB alongside bench tools; builds follow Allow changes; hardware programming requires its own approval.');
}
run().catch(e=>{console.error(e);process.exitCode=1;});
