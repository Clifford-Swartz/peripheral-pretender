'use strict';
const assert=require('node:assert/strict'),Module=require('node:module'),fs=require('node:fs/promises'),os=require('node:os'),path=require('node:path');
const factories=[],starts=[],ends=[];let hardwareId=0,nextId=1,source,tracker,session,delayed,variable='42',physicalCalls=0,lastSet;
class Position{constructor(line,character){this.line=line;this.character=character;}}
class Location{constructor(uri,position){this.uri=uri;this.range={start:position};}}
class SourceBreakpoint{constructor(location,enabled,condition,hitCondition){Object.assign(this,{location,enabled,condition,hitCondition,id:'bp'+nextId++});}}
class FunctionBreakpoint{constructor(functionName,enabled,condition,hitCondition){Object.assign(this,{functionName,enabled,condition,hitCondition,id:'bp'+nextId++});}}
const disposable=()=>({dispose(){}});
const vscode={Position,Location,SourceBreakpoint,FunctionBreakpoint,Uri:{file:p=>({fsPath:p})},extensions:{all:[],getExtension:()=>({activate:async()=>({})})},
 workspace:{isTrusted:true,getWorkspaceFolder:()=>({uri:{fsPath:source}}),openTextDocument:async uri=>({uri,lineCount:10})},
 debug:{activeDebugSession:undefined,breakpoints:[],registerDebugAdapterTrackerFactory:(_type,f)=>{factories.push(f);return disposable();},
 onDidStartDebugSession:fn=>{starts.push(fn);return disposable();},onDidTerminateDebugSession:fn=>{ends.push(fn);return disposable();},
 addBreakpoints:items=>vscode.debug.breakpoints.push(...items),removeBreakpoints:items=>{vscode.debug.breakpoints=vscode.debug.breakpoints.filter(b=>!items.includes(b));},
 startDebugging:async(_folder,config,options)=>{
   assert.equal(options.suppressSaveBeforeStart,true);
   const hardware=config.type==='pp-hardware';assert(['twin','pp-hardware'].includes(config.type));
   session={id:hardware?'hw'+(++hardwareId):'sim1',name:hardware?'hardware':'sim',type:hardware?'pp-hardware':'cppdbg',configuration:hardware?config:{ppTwin:{program:config.program,target:'simulator'}},customRequest:request};
   tracker=factories[hardware?1:0].createDebugAdapterTracker(session);tracker.onDidSendMessage({type:'response',command:'initialize',success:true,body:{supportsSetVariable:true}});
   vscode.debug.activeDebugSession=session;starts.forEach(fn=>fn(session));if(hardware&&config.stopOnEntry===false)tracker.onDidSendMessage({type:'event',event:'continued'});else stopped();return true;
 },stopDebugging:async s=>{vscode.debug.activeDebugSession=undefined;ends.forEach(fn=>fn(s));}},
};
function stopped(){tracker.onDidSendMessage({type:'event',event:'stopped',body:{threadId:1,reason:'breakpoint'}});}
async function request(command,args){
 if(command==='setInstructionBreakpoints'||command==='setDataBreakpoints'){
  const message={type:'request',seq:nextId++,command,arguments:structuredClone(args)};tracker.onWillReceiveMessage(message);assert(!('_ppTargetBreakpoint' in message.arguments));
  const reply={type:'response',request_seq:message.seq,command,success:true,body:{breakpoints:message.arguments.breakpoints.map((_,i)=>({id:9000+i,verified:true}))}};tracker.onDidSendMessage(reply);return reply.body;
 }
 if(command==='dataBreakpointInfo')return {dataId:'test:angle',description:'angle',accessTypes:['write'],canPersist:false};
 if(command==='threads')return {threads:[{id:1,name:'CPU'}]};
 if(command==='stackTrace')return {stackFrames:[{id:11,name:'main',line:2,source:{path:path.join(source,'main.c')}}],totalFrames:1};
 if(command==='scopes')return {scopes:[{name:'Locals',variablesReference:20},{name:'Registers',variablesReference:30}]};
 if(command==='variables'){
  if(delayed)return new Promise(resolve=>{delayed=()=>resolve({variables:[{name:'angle',value:'old',variablesReference:0}]});});
  return {variables:args.variablesReference===30?[0,1,2].map(i=>({name:'r'+i,value:String(i),variablesReference:0})):[{name:'angle',value:variable,variablesReference:0}]};
 }
 if(command==='setVariable'||command==='setExpression'){lastSet={command,args};variable=args.value;return {value:variable};}
 if(command==='evaluate'){if(args.context==='repl'){assert(['-exec tbreak main','-exec monitor pause','-exec monitor start','-exec monitor cpu ExecutionMode SingleStep','-exec monitor machine Reset','-exec monitor cpu PC','-exec maintenance flush register-cache','-exec p/x $pc','-exec delete 99'].includes(args.expression));return {result:'Temporary breakpoint 99'};}if(args.expression==='unknown')throw new Error('Failed to resolve expression: unknown');return {result:variable,variablesReference:0};}
 if(command==='readMemory')return {address:'0x20000000',data:Buffer.from([1,2]).toString('base64'),unreadableBytes:2};
 if(command==='disassemble')return {instructions:[{address:'0x100',instruction:'nop'}]};
 if(['next','stepIn','stepOut','continue','pause','restart'].includes(command)){
  if(command==='restart')assert.deepEqual(args,{});
  tracker.onDidSendMessage({type:'event',event:'continued'});if(command!=='continue')stopped();return {};
 }
 throw new Error('Unexpected request '+command);
}
async function run(){
 source=await fs.mkdtemp(path.join(os.tmpdir(),'pp-debug-'));
 const elf=path.join(source,'test.elf'),bytes=Buffer.alloc(20);bytes.writeUInt32BE(0x7f454c46);bytes.writeUInt16LE(40,18);await fs.writeFile(elf,bytes);
 let hostState='connected';
 const host={prepare:async config=>({...config,type:'pp-hardware',ppHardware:{...config.ppHardware,generation:1}}),stop:async()=>{},status:()=>({state:hostState,generation:1})};
 const load=Module._load;Module._load=function(id,...args){return id==='vscode'?vscode:id==='../hardware'?{hardwareType:'pp-hardware',hardwareHost:()=>host,hardwareStatus:()=>host.status()}:load.call(this,id,...args);};
 const {DebugTools}=require('../out/agent/debugger');Module._load=load;
 const tools=new DebugTools(async input=>{const resolved=path.resolve(source,input);if(!resolved.startsWith(source+path.sep))throw new Error('outside project');return resolved;});
 try{
  await assert.rejects(()=>tools.call('workspace_debug_start',{program:'../outside.elf'}),/outside/);
  await assert.rejects(()=>tools.call('workspace_debug_start',{program:elf,revision:1.5}),/integer/);
  let value=await tools.call('workspace_debug_start',{program:elf,board:'ev15n46a'});assert(value.started);
  let state=value.sessions[0],args={session_id:state.session_id,stop_id:state.stop_id};assert.equal(state.state,'stopped');
  await assert.rejects(()=>tools.call('workspace_debug_control',{session_id:state.session_id,action:'detach'}),/owned hardware/);
  tracker.onDidSendMessage({type:'event',event:'stopped',body:{threadId:1,reason:'data breakpoint',hitBreakpointIds:[1000000001,1000000001,'2',-1,NaN,2**31]}});
  value=await tools.call('workspace_debug_status',{});assert.deepEqual(value.current_stop.hit_breakpoint_ids,[1000000001,-1]);value.current_stop.hit_breakpoint_ids.push(7);assert.deepEqual((await tools.call('workspace_debug_status',{})).current_stop.hit_breakpoint_ids,[1000000001,-1]);
  tracker.onDidSendMessage({type:'event',event:'continued'});assert.equal((await tools.call('workspace_debug_status',{})).sessions[0].hit_breakpoint_ids,undefined);stopped();
  value=await tools.call('workspace_debug_status',{});assert.equal(value.current_stop.hit_breakpoint_ids,undefined);state=value.sessions[0];args={session_id:state.session_id,stop_id:state.stop_id};
  await tools.call('workspace_debug_stack',args);await tools.call('workspace_debug_scopes',{...args,frame_id:11});
  assert.equal((await tools.call('workspace_debug_variables',{...args,variables_reference:20})).variables[0].value,'42');
  assert.deepEqual((await tools.call('workspace_debug_variables',{...args,variables_reference:30,start:1,limit:1})).variables.map(v=>v.name),['r1']);
  await tools.call('workspace_debug_set_variable',{...args,variables_reference:20,name:'angle',value:'-1'});
  await assert.rejects(()=>tools.call('workspace_debug_scopes',{...args,frame_id:11}),/stack/);
  await tools.call('workspace_debug_stack',args);await tools.call('workspace_debug_scopes',{...args,frame_id:11});
  assert.equal((await tools.call('workspace_debug_evaluate',{...args,frame_id:11,expression:'angle'})).result,'-1');
  await assert.rejects(()=>tools.call('workspace_debug_set_expression',{...args,frame_id:11,expression:'angle',value:'-2'}),/does not advertise/);
  tracker.onDidSendMessage({type:'response',command:'initialize',success:true,body:{supportsSetExpression:true,supportsSetVariable:true}});
  await assert.rejects(()=>tools.call('workspace_debug_set_expression',{...args,frame_id:11,expression:'other',value:'0'}),/Evaluate this expression/);
  await tools.call('workspace_debug_set_expression',{...args,frame_id:11,expression:'angle',value:'-2'});
  await tools.call('workspace_debug_stack',args);await tools.call('workspace_debug_scopes',{...args,frame_id:11});assert.equal((await tools.call('workspace_debug_evaluate',{...args,frame_id:11,expression:'angle'})).result,'-2');
  await tools.call('workspace_debug_variables',{...args,variables_reference:30});
  const registerWrite=await tools.call('workspace_debug_set_variable',{...args,variables_reference:30,name:'r1',value:'0x55'});assert.equal(registerWrite.backend_request,'setExpression');assert.equal(registerWrite.register_expression,'$r1');assert.equal(lastSet.args.expression,'$r1');assert.equal(lastSet.args.frameId,11);
  await tools.call('workspace_debug_stack',args);await tools.call('workspace_debug_scopes',{...args,frame_id:11});
  await assert.rejects(()=>tools.call('workspace_debug_evaluate',{...args,frame_id:11,expression:'-exec shell whoami'}),/console commands/);
  await assert.rejects(()=>tools.call('workspace_debug_read_memory',{...args,memory_reference:'0x20000000',count:4}),/does not advertise/);
  tracker.onDidSendMessage({type:'response',command:'initialize',success:true,body:{supportsReadMemoryRequest:true,supportsDisassembleRequest:true}});
  value=await tools.call('workspace_debug_read_memory',{...args,memory_reference:'0x20000000',count:4});assert.equal(value.unreadable_bytes,2);assert.equal(Buffer.from(value.data_base64,'base64').length,2);
  value=await tools.call('workspace_debug_read_memory',{...args,memory_reference:'0x20000000',count:1});assert.equal(Buffer.from(value.data_base64,'base64').length,1);
  tracker.onDidSendMessage({type:'event',event:'capabilities',body:{capabilities:{supportsInstructionBreakpoints:true,supportsDataBreakpoints:true,supportsConditionalBreakpoints:true,supportsHitConditionalBreakpoints:true}}});
  await assert.rejects(()=>tools.call('workspace_debug_add_function_breakpoint',{function_name:'checkpoint',condition:'angle==4'}),/MIEngine ignores/);
  await assert.rejects(()=>tools.call('workspace_debug_add_function_breakpoint',{function_name:'checkpoint',hit_condition:'3'}),/MIEngine ignores/);
  await assert.rejects(()=>tools.call('workspace_debug_add_instruction_breakpoint',{...args,instruction_reference:'0x100'}),/Disassemble/);
  await tools.call('workspace_debug_disassemble',{...args,memory_reference:'0x100',count:1});
  const instruction=await tools.call('workspace_debug_add_instruction_breakpoint',{...args,instruction_reference:'0x100'});assert(instruction.binding.verified);
  await assert.rejects(()=>tools.call('workspace_debug_set_target_breakpoint',{...args,id:instruction.id,enabled:'true'}),/boolean/);
  await tools.call('workspace_debug_set_target_breakpoint',{...args,id:instruction.id,enabled:false});
  await assert.rejects(()=>tools.call('workspace_debug_remove_breakpoint',{id:instruction.id}),/session_id/);
  await tools.call('workspace_debug_remove_breakpoint',{...args,id:instruction.id});
  await assert.rejects(()=>tools.call('workspace_debug_data_breakpoint_info',{...args,frame_id:11,expression:'other'}),/Evaluate/);
  await tools.call('workspace_debug_evaluate',{...args,frame_id:11,expression:'angle'});
  const info=await tools.call('workspace_debug_data_breakpoint_info',{...args,frame_id:11,expression:'angle'});assert.equal(info.data_id,'test:angle');
  await assert.rejects(()=>tools.call('workspace_debug_add_data_breakpoint',{...args,data_id:info.data_id,access_type:'read'}),/access_type/);
  const data=await tools.call('workspace_debug_add_data_breakpoint',{...args,data_id:info.data_id,access_type:'write'});assert(data.binding.verified);
  await tools.call('workspace_debug_remove_breakpoint',{...args,id:data.id});
  tracker.onDidSendMessage({type:'event',event:'invalidated'});
  await assert.rejects(()=>tools.call('workspace_debug_add_data_breakpoint',{...args,data_id:info.data_id,access_type:'write'}),/data_breakpoint_info/);
  await tools.call('workspace_debug_stack',args);await tools.call('workspace_debug_scopes',{...args,frame_id:11});
  await assert.rejects(()=>tools.call('workspace_debug_variables',{...args,variables_reference:20,limit:101}),/integer/);
  const human=new SourceBreakpoint(new Location(vscode.Uri.file(path.join(source,'main.c')),new Position(0,0)),true);vscode.debug.breakpoints.push(human);
  const added=await tools.call('workspace_debug_add_breakpoint',{path:path.join(source,'main.c'),line:2});
  const binding=async()=>(await tools.call('workspace_debug_breakpoints',{})).breakpoints.find(b=>b.id===added.id).bindings;
  assert.deepEqual(await binding(),[]);
  await assert.rejects(()=>tools.call('workspace_debug_control',{...args,action:'continue'}),/not verified/);
  tracker.onWillReceiveMessage({type:'request',seq:900,command:'setBreakpoints',arguments:{source:{path:path.join(source,'main.c')},breakpoints:[{line:2}]}});
  assert.equal((await binding())[0].pending,true);assert.equal((await binding())[0].verified,false);
  tracker.onDidSendMessage({type:'response',request_seq:900,command:'setBreakpoints',success:true,body:{breakpoints:[{id:80,verified:false,message:'Waiting for target'}]}});
  assert.equal((await binding())[0].verified,false);assert.equal((await binding())[0].message,'Waiting for target');
  tracker.onDidSendMessage({type:'event',event:'breakpoint',body:{reason:'changed',breakpoint:{id:80,verified:true,line:3}}});
  assert.equal((await binding())[0].verified,true);assert.equal((await binding())[0].line,3);
  await tools.call('workspace_debug_remove_breakpoint',{id:added.id});assert.deepEqual(vscode.debug.breakpoints,[human]);
  tracker.onDidSendMessage({type:'response',command:'initialize',success:true,body:{supportsFunctionBreakpoints:true,supportsConditionalBreakpoints:false}});
  await assert.rejects(()=>tools.call('workspace_debug_add_function_breakpoint',{function_name:'checkpoint',condition:'phase==1'}),/conditional breakpoint support/);
  const manualFunction=new FunctionBreakpoint('manual_symbol',true);vscode.debug.breakpoints.push(manualFunction);
  const fb=await tools.call('workspace_debug_add_function_breakpoint',{function_name:'checkpoint'});
  tracker.onDidSendMessage({type:'event',event:'capabilities',body:{capabilities:{supportsFunctionBreakpoints:false}}});
  await assert.rejects(()=>tools.call('workspace_debug_add_function_breakpoint',{function_name:'other'}),/function breakpoint support/);
  tracker.onDidSendMessage({type:'event',event:'capabilities',body:{capabilities:{supportsFunctionBreakpoints:true}}});
  const functionBinding=async()=>(await tools.call('workspace_debug_breakpoints',{})).breakpoints.find(b=>b.id===fb.id);
  assert.equal((await functionBinding()).kind,'function');assert.equal((await functionBinding()).function_name,'checkpoint');
  await assert.rejects(()=>tools.call('workspace_debug_control',{...args,action:'continue'}),/not verified/);
  const request={type:'request',command:'setFunctionBreakpoints',arguments:{breakpoints:[{name:'manual_symbol'},{name:'checkpoint'}]}};
  tracker.onWillReceiveMessage({...request,seq:901});tracker.onWillReceiveMessage({...request,seq:902});
  tracker.onDidSendMessage({type:'response',request_seq:901,success:true,body:{breakpoints:[{id:90,verified:true},{id:91,verified:true}]}});
  assert((await functionBinding()).bindings[0].pending,'Old response must not verify a newer breakpoint request');
  tracker.onDidSendMessage({type:'response',request_seq:902,success:true,body:{breakpoints:[{id:92,verified:true},{id:93,verified:true}]}});
  assert((await functionBinding()).bindings[0].verified);
  tracker.onDidSendMessage({type:'event',event:'breakpoint',body:{reason:'removed',breakpoint:{id:93,verified:true}}});
  await assert.rejects(()=>tools.call('workspace_debug_control',{...args,action:'continue'}),/not verified/);
  await tools.call('workspace_debug_remove_breakpoint',{id:fb.id});assert.deepEqual(vscode.debug.breakpoints,[human,manualFunction]);vscode.debug.removeBreakpoints([manualFunction]);
  await tools.call('workspace_debug_stack',args);await tools.call('workspace_debug_scopes',{...args,frame_id:11});
  delayed=true;const beforeManualWrite=tools.call('workspace_debug_variables',{...args,variables_reference:20});
  while(typeof delayed!=='function')await new Promise(r=>setImmediate(r));
  tracker.onWillReceiveMessage({type:'request',seq:2001,command:'setVariable'});tracker.onWillReceiveMessage({type:'request',seq:2002,command:'setExpression'});
  tracker.onDidSendMessage({type:'response',request_seq:2001,command:'setVariable',success:true});assert.equal((await tools.call('workspace_debug_status',{})).sessions[0].state,'busy');
  tracker.onDidSendMessage({type:'response',request_seq:2002,command:'setExpression',success:true});assert.equal((await tools.call('workspace_debug_status',{})).sessions[0].state,'stopped');
  delayed();delayed=null;await assert.rejects(()=>beforeManualWrite,/inspection changed/);
  await tools.call('workspace_debug_stack',args);tracker.onDidSendMessage({type:'event',event:'invalidated',body:{areas:['variables']}});
  await assert.rejects(()=>tools.call('workspace_debug_scopes',{...args,frame_id:11}),/stack/);
  await tools.call('workspace_debug_control',{...args,action:'next'});
  await assert.rejects(()=>tools.call('workspace_debug_stack',args),/Debugger moved/);
  state=(await tools.call('workspace_debug_status',{})).sessions.find(s=>s.session_id===args.session_id);args={session_id:state.session_id,stop_id:state.stop_id};
  await assert.rejects(()=>tools.call('workspace_debug_control',{...args,action:'restart'}),/restart support/);
  tracker.onDidSendMessage({type:'response',command:'initialize',success:true,body:{supportsRestartRequest:true}});
  await tools.call('workspace_debug_control',{...args,action:'restart'});await assert.rejects(()=>tools.call('workspace_debug_stack',args),/Debugger moved/);
  state=(await tools.call('workspace_debug_status',{})).sessions[0];args={session_id:state.session_id,stop_id:state.stop_id};
  session.configuration.ppTwin.engine='renode';tracker.onDidSendMessage({type:'response',command:'initialize',success:true,body:{}});
  assert((await tools.call('workspace_debug_status',{})).sessions[0].restart_supported);
  await tools.call('workspace_debug_control',{...args,action:'restart'});await assert.rejects(()=>tools.call('workspace_debug_stack',args),/Debugger moved/);stopped();
  state=(await tools.call('workspace_debug_status',{})).sessions[0];args={session_id:state.session_id,stop_id:state.stop_id};
  await assert.rejects(()=>tools.call('workspace_debug_variables',{...args,variables_reference:20}),/scopes/);
  await tools.call('workspace_debug_stack',args);await tools.call('workspace_debug_scopes',{...args,frame_id:11});
  delayed=true;const pending=tools.call('workspace_debug_variables',{...args,variables_reference:20});
  tracker.onDidSendMessage({type:'event',event:'continued'});stopped();delayed();delayed=null;
  await assert.rejects(()=>pending,/moved.*during/);
  vscode.debug.activeDebugSession={id:'hardware',type:'mplab-core-da',configuration:{},customRequest:()=>{physicalCalls++;}};
  assert.equal((await tools.call('workspace_debug_status',{})).active_controllable,false);
  await assert.rejects(()=>tools.call('workspace_debug_control',{session_id:'hardware',action:'pause'}),/simulator/);
  await assert.rejects(()=>tools.call('workspace_debug_add_breakpoint',{path:path.join(source,'main.c'),line:3}),/not a Peripheral/);
  assert.equal(physicalCalls,0);
  vscode.debug.activeDebugSession=undefined;
  const hardware={program:elf,device:'AVR64EA48',tool:'PKOB nano',serial:'test-probe',interface:'UPDI'};
  await assert.rejects(()=>tools.call('workspace_debug_start_hardware',{...hardware,serial:'${command:pickTool}'}),/literal serial/);
  await assert.rejects(()=>tools.call('workspace_debug_start_hardware',{...hardware,interface:'guess'}),/interface/);
  await assert.rejects(()=>tools.call('workspace_debug_start_hardware',{...hardware,software_breakpoints:'true'}),/software_breakpoints must be a boolean/);
  value=await tools.call('workspace_debug_start_hardware',hardware);assert(value.started&&value.active_controllable);
  assert.equal(value.sessions[0].target,'physical');assert.equal(value.current_stop.session_id,'hw1');
  vscode.debug.activeDebugSession={...session};assert.equal((await tools.call('workspace_debug_status',{})).sessions[0].session_id,'hw1');vscode.debug.activeDebugSession=session;
  assert.equal(session.configuration.stopOnEntry,true);
  assert.equal(session.configuration.properties,undefined,'An omitted option must preserve legacy launch properties');
  state=value.sessions.find(s=>s.target==='physical');assert.equal(state.device,'AVR64EA48');
  args={session_id:state.session_id,stop_id:state.stop_id};
  await assert.rejects(()=>tools.call('workspace_debug_control',{session_id:state.session_id,action:'continue'}),/stop_id is required.*copy both/);
  await assert.rejects(()=>tools.call('workspace_debug_control',{...args,action:'continue',granularity:'statement'}),/Step granularity/);
  await assert.rejects(()=>tools.call('workspace_debug_resume',{session_id:state.session_id}),/Debugger moved/);
  value=await tools.call('workspace_debug_wait',{session_id:state.session_id,after_stop_id:state.stop_id,timeout_ms:0});assert.equal(value.observed_stop,false);assert.equal(value.current_stop,undefined);
  setTimeout(stopped,25);
  value=await tools.call('workspace_debug_resume',{...args,wait_for_stop_ms:1000});assert(value.observed_stop&&!value.timed_out);
  assert.equal(value.current_stop.stop_id,args.stop_id+1);
  const ownedSession=vscode.debug.activeDebugSession;vscode.debug.activeDebugSession={id:'other',type:'unrelated',configuration:{}};
  const waited=await tools.call('workspace_debug_wait',{session_id:args.session_id,timeout_ms:0});assert.equal(waited.current_stop.session_id,args.session_id);
  vscode.debug.activeDebugSession=ownedSession;
  await assert.rejects(()=>tools.call('workspace_debug_stack',args),/Debugger moved/);
  args={session_id:value.current_stop.session_id,stop_id:value.current_stop.stop_id};
  const snapshot=await tools.call('workspace_debug_snapshot',{...args,expressions:['angle']});
  assert.equal(snapshot.current_stop.stop_id,args.stop_id);assert.equal(snapshot.frames[0].name,'main');assert.equal(snapshot.expressions[0].result,variable);
  assert(snapshot.variables.some(s=>s.scope==='Locals'));
  tracker.onDidSendMessage({type:'event',event:'stopped',body:{threadId:1,reason:'data breakpoint',hitBreakpointIds:[321]}});state=(await tools.call('workspace_debug_status',{})).sessions.find(s=>s.target==='physical');args={session_id:state.session_id,stop_id:state.stop_id};await tools.call('workspace_debug_stack',args);await tools.call('workspace_debug_scopes',{...args,frame_id:11});
  hostState='lost';assert.equal((await tools.call('workspace_debug_status',{})).current_stop,undefined);assert.equal((await tools.call('workspace_debug_status',{})).sessions.find(s=>s.target==='physical').hit_breakpoint_ids,undefined);
  await assert.rejects(()=>tools.call('workspace_debug_snapshot',args),/live PP/);hostState='connected';
  delayed=true;const disconnectedRead=tools.call('workspace_debug_variables',{...args,variables_reference:20});
  while(typeof delayed!=='function')await new Promise(r=>setImmediate(r));
  hostState='lost';delayed();delayed=null;await assert.rejects(()=>disconnectedRead,/moved/);hostState='connected';
  const partial=await tools.call('workspace_debug_snapshot',{...args,expressions:['unknown','angle']});assert.match(partial.expressions[0].error,/resolve/);assert.equal(partial.expressions[1].result,variable);assert(partial.variables.length);
  await assert.rejects(()=>tools.call('workspace_debug_snapshot',{...args,expressions:Array(9).fill('angle')}),/eight/);
  delayed=true;const racing=tools.call('workspace_debug_snapshot',{...args,expressions:['angle']});
  while(typeof delayed!=='function')await new Promise(r=>setImmediate(r));
  tracker.onDidSendMessage({type:'event',event:'continued'});stopped();delayed();delayed=null;
  await assert.rejects(()=>racing,/moved/);
  state=(await tools.call('workspace_debug_status',{})).sessions.find(s=>s.target==='physical');args={session_id:state.session_id,stop_id:state.stop_id};
  await tools.call('workspace_debug_stack',args);await tools.call('workspace_debug_scopes',{...args,frame_id:11});
  assert.equal((await tools.call('workspace_debug_variables',{...args,variables_reference:30})).variables[0].name,'r0');
  await assert.rejects(()=>tools.call('workspace_debug_control',{...args,action:'stepIn',granularity:'instruction'}),/adapter support/);
  tracker.onDidSendMessage({type:'response',command:'initialize',success:true,body:{supportsSteppingGranularity:true}});
  await tools.call('workspace_debug_control',{...args,action:'stepIn',granularity:'instruction'});
  state=(await tools.call('workspace_debug_status',{})).sessions.find(s=>s.target==='physical');args={session_id:state.session_id,stop_id:state.stop_id};
  await tools.call('workspace_debug_control',{...args,action:'next'});
  await assert.rejects(()=>tools.call('workspace_debug_stack',args),/Debugger moved/);
  await tools.call('workspace_debug_control',{session_id:state.session_id,action:'stop'});
  value=await tools.call('workspace_debug_start_hardware',{...hardware,stop_on_entry:false,software_breakpoints:true});assert.equal(session.configuration.stopOnEntry,false);
  assert.equal(session.configuration.properties['debugoptions.useswbreakpoints'],'true');
  assert.equal(value.current_stop,undefined);
  const paused=await tools.call('workspace_debug_control',{session_id:session.id,action:'pause'});assert.equal(paused.current_stop.session_id,session.id);
  await tools.call('workspace_debug_control',{session_id:session.id,action:'stop'});
  const originalPrepare=host.prepare;let preparationPending=false;
  host.prepare=async(_config,signal)=>new Promise((_,reject)=>{assert(signal);preparationPending=true;signal.addEventListener('abort',()=>reject(Error('controlled preparation cancelled')),{once:true});});
  const preparing=tools.call('workspace_debug_start_hardware',hardware),cancelled=assert.rejects(preparing,/cancelled/);
  while(!preparationPending)await new Promise(r=>setTimeout(r,1));tools.cancelLaunches();await cancelled;host.prepare=originalPrepare;
  const originalStatus=host.status,originalStop=host.stop;let detachCalls=[],detachStops=[],badCleanup=false;
  host.status=()=>({state:hostState,generation:1,process_guard:{stopped:hostState==='idle'&&!badCleanup,observed_processes:badCleanup?1:0}});
  host.stop=async(lost,generation)=>{detachStops.push({lost,generation});hostState='idle';const ended=session;vscode.debug.activeDebugSession=undefined;ends.forEach(fn=>fn(ended));};
  try{
   hostState='connected';await tools.call('workspace_debug_start_hardware',hardware);
   const id=session.id;await assert.rejects(()=>tools.call('workspace_debug_control',{session_id:id,action:'detach'}),/terminateDebuggee/);
   assert.equal(detachStops.length,0);
   tracker.onDidSendMessage({type:'event',event:'capabilities',body:{capabilities:{supportTerminateDebuggee:true,supportSuspendDebuggee:false}}});
   session.customRequest=async(command,request)=>{detachCalls.push({command,args:request});assert.equal(command,'disconnect');return {};};
   host.status=()=>({state:'connected',generation:2});await assert.rejects(()=>tools.call('workspace_debug_control',{session_id:id,action:'detach'}),/live PP/);assert.equal(detachCalls.length,0);
   host.status=()=>({state:hostState,generation:1,process_guard:{stopped:hostState==='idle'&&!badCleanup,observed_processes:badCleanup?1:0}});
   const released=await tools.call('workspace_debug_control',{session_id:id,action:'detach'});assert.equal(released.target_execution,'not_verified');assert.equal(released.hardware_host.state,'idle');
   assert.deepEqual(detachCalls,[{command:'disconnect',args:{terminateDebuggee:false,restart:false}}]);assert.deepEqual(detachStops,[{lost:false,generation:1}]);
   hostState='connected';await tools.call('workspace_debug_start_hardware',hardware);tracker.onDidSendMessage({type:'event',event:'capabilities',body:{capabilities:{supportTerminateDebuggee:true}}});
   session.customRequest=async()=>{throw Error('controlled detach rejection');};
   await assert.rejects(()=>tools.call('workspace_debug_control',{session_id:session.id,action:'detach'}),/controlled detach rejection/);assert.equal(detachStops.length,2);assert.equal(hostState,'idle');
   hostState='connected';await tools.call('workspace_debug_start_hardware',hardware);tracker.onDidSendMessage({type:'event',event:'capabilities',body:{capabilities:{supportTerminateDebuggee:true}}});
   session.customRequest=()=>new Promise(()=>{});const realTimeout=global.setTimeout;
   try{global.setTimeout=(fn,ms,...rest)=>realTimeout(fn,ms===30000?1:ms,...rest);await assert.rejects(()=>tools.call('workspace_debug_control',{session_id:session.id,action:'detach'}),/detach response timed out/);}
   finally{global.setTimeout=realTimeout;}assert.equal(detachStops.length,3);assert.equal(hostState,'idle');
   hostState='connected';await tools.call('workspace_debug_start_hardware',hardware);tracker.onDidSendMessage({type:'event',event:'capabilities',body:{capabilities:{supportTerminateDebuggee:true}}});
   badCleanup=true;session.customRequest=async()=>({});await assert.rejects(()=>tools.call('workspace_debug_control',{session_id:session.id,action:'detach'}),/release is unconfirmed/);
  }finally{host.status=originalStatus;host.stop=originalStop;hostState='connected';}
  vscode.workspace.isTrusted=false;await assert.rejects(()=>tools.call('workspace_debug_status',{}),/Trust/);
  console.log('PASS: shared debugger state, references, manual-step races, variables, breakpoints, memory limits, command rejection and physical-session isolation.');
 }finally{tools.dispose();}
}
run().catch(error=>{console.error(error);process.exitCode=1;});
