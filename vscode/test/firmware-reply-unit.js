'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs/promises'),path=require('node:path'),os=require('node:os'),http=require('node:http'),crypto=require('node:crypto');
const {firmwareReply}=require('../out/agent/firmware-reply'),{runAgenticQuery}=require('../out/agent/loop');
async function run(){
 const root=await fs.mkdtemp(path.join(os.tmpdir(),'pp-firmware-reply-'));
 const plan={config_path:path.join(root,'.pp/firmware-test.json'),target:{device:'PIC32CM5164JH01048',serial:'fixture-only'},
  simulation:{coverage:{limitations:['Historical evidence '.repeat(6000)],gaps:[{kind:'unsupported_fixture',detail:'A real unresolved gap'}]}},
  plan_id:'d'.repeat(64)};
 const original={text:JSON.stringify(plan),isError:false};let server;
 try{
  const reply=await firmwareReply('workspace_firmware_plan',original,[root]),parsed=JSON.parse(reply.text);
  assert(reply.text.length<24000);assert.equal(parsed.plan_id,plan.plan_id);assert.deepEqual(parsed.simulation.coverage.gaps,plan.simulation.coverage.gaps);
  const full=await fs.readFile(parsed._full_result.path,'utf8');assert.deepEqual(JSON.parse(full),plan);assert(full.includes('\n  "plan_id":'));
  assert.equal(crypto.createHash('sha256').update(full).digest('hex'),parsed._full_result.sha256);
  assert.equal((await firmwareReply('workspace_firmware_plan',original,[root])).text,reply.text);
  const small={text:'{"plan_id":"short"}',isError:false},error={text:'fixture error',isError:true};
  assert.equal(await firmwareReply('workspace_firmware_plan',small,[root]),small);assert.equal(await firmwareReply('workspace_firmware_plan',error,[root]),error);
  let step=0,verified=false;const events=[];
  server=http.createServer(async(req,res)=>{
   let raw='';for await(const c of req)raw+=c;const request=JSON.parse(raw);
   if(step===1){const actual=JSON.parse(request.messages.at(-1).content);assert.equal(actual.plan_id,plan.plan_id);assert(actual._full_result);}
   const name=step===0?'workspace_firmware_plan':step===1?'workspace_firmware_verify':undefined;
   const delta=name?{tool_calls:[{index:0,id:'reply-'+step,type:'function',function:{name,arguments:JSON.stringify(step===1?{plan_id:plan.plan_id}:{})}}]}:{content:'Recorded results checked.'};
   res.writeHead(200,{'content-type':'text/event-stream'});res.end('data: '+JSON.stringify({choices:[{delta,finish_reason:name?'tool_calls':'stop'}]})+'\n\ndata: [DONE]\n\n');step++;
  });
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
  await runAgenticQuery({url:`http://127.0.0.1:${server.address().port}/chat/completions`,headers:{},model:'fixture',messages:[],
   tools:['workspace_firmware_plan','workspace_firmware_verify'].map(name=>({server:'fixture',name,qualifiedName:name,description:'fixture',inputSchema:{type:'object'}})),
   send:e=>events.push(e),callTool:async(name,args)=>{
    if(name==='workspace_firmware_plan')return firmwareReply(name,original,[root]);
    assert.equal(args.plan_id,plan.plan_id);verified=true;return {text:'{"status":"passed"}',isError:false};
   }});
  assert(verified);assert(!events.some(e=>e.type==='error'));assert.equal(step,3);
  await fs.writeFile(parsed._full_result.path,'tampered fixture');
  await assert.rejects(()=>firmwareReply('workspace_firmware_plan',original,[root]));
  console.log('PASS: oversized firmware metadata retains valid JSON, exact approval ID and unresolved gaps through the real chat loop; full hashed evidence is immutable and readable.');
 }finally{
  if(server){server.closeAllConnections();await new Promise(r=>server.close(r));}
  assert(root.startsWith(path.resolve(os.tmpdir())+path.sep));await fs.rm(root,{recursive:true,force:true});
 }
}
run().catch(e=>{console.error(e);process.exitCode=1;});
