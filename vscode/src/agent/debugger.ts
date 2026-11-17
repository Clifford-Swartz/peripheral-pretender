/* Shared VS Code DAP tools: the human and assistant use one debug session. */
import * as vscode from 'vscode';
import * as fs from 'fs/promises';
import type {McpTool} from '../mcp/manager';
import {elfArch,debugLaunchError,beginPreparedDebugLaunch,cancelPreparedDebugLaunch} from '../debug';
import {randomUUID} from 'crypto';
import * as path from 'path';
import {isMiDebugType,PP_MI_DEBUG_TYPE} from '../mi-adapter';
import {hardwareHost,hardwareStatus,hardwareType} from '../hardware';
import {TargetBreakpoints} from './target-breakpoints';

type Args=Record<string,unknown>;
type State='starting'|'running'|'stopped'|'busy'|'unknown'|'ended';
interface RecordState {
    session:vscode.DebugSession;state:State;stopId:number;thread?:number;reason?:string;hitIds?:number[];
    capabilities:Args;inspectionEpoch:number;frames:Set<number>;refs:Set<number>;registerFrames:Map<number,number>;names:Map<number,Set<string>>;expressions:Map<number,Set<string>>;bindings:Map<string,any>;
    instructions:Set<string>;dataInfo:Map<string,any>;
}
const targetSets=new Map<string,TargetBreakpoints>();
const targetChanges=new Set<()=>void>();
const liveTools=new Set<DebugTools>();
const targetsFor=(id:string)=>{let value=targetSets.get(id);if(!value){value=new TargetBreakpoints(()=>{for(const fn of targetChanges)fn();});targetSets.set(id,value);}return value;};
function functionSettingsError(type:string,condition:unknown,hit:unknown):string|undefined{
    if(isMiDebugType(type)&&(condition!==undefined&&condition!==''||hit!==undefined&&hit!==''))return 'cppdbg/MIEngine ignores conditions and hit counts when creating function breakpoints. Use a source breakpoint at the function instead; an ordinary function breakpoint is supported.';
}
const integer={type:'integer',minimum:0},session={type:'string'},stop={type:'integer',minimum:1};
function tool(name:string,description:string,properties:Args={},required:string[]=[]):McpTool{
    return {server:'workspace',name:'debug_'+name,qualifiedName:'workspace_debug_'+name,description,
        inputSchema:{type:'object',properties,required,additionalProperties:false}};
}
const stopped={session_id:session,stop_id:{...stop,description:'Copy the current stopped stop_id from debug_status. Required for every inspection and continue/step; a new stop invalidates the old value.'}};
const sourceKey=(file:string)=>{const p=path.normalize(file);return process.platform==='win32'?p.toLowerCase():p;};
export const debugTools:McpTool[]=[
    tool('status','List shared debug sessions, target kind, stopped-generation tokens and installed adapters. Hardware control requires an explicit PP hardware launch.'),
    tool('start_hardware','Program and debug a physical device through the official MPLAB adapter. Requires explicit user authorization for this exact device, probe serial and ELF. Entry halt uses a temporary breakpoint slot: launch before adding source breakpoints, or explicitly set stop_on_entry=false to run to existing breakpoints. software_breakpoints enables the vendor software-breakpoint option for this launch and may patch program memory. Launch acceptance is not a breakpoint hit.',{program:{type:'string'},device:{type:'string'},tool:{type:'string'},serial:{type:'string'},interface:{type:'string',enum:['UPDI','SWD','ICSP','JTAG','PDI','4-Wire JTAG','2-wire JTAG']},stop_on_entry:{type:'boolean',default:true},software_breakpoints:{type:'boolean',default:false},symbol_load_strategy:{type:'string',enum:['On-demand','Preprocess']}},['program','device','tool','serial','interface']),
    tool('resume','Continue a stopped shared session. Both session_id and stop_id are REQUIRED. Optionally wait up to 30 seconds for a NEW observed stop, returning current_stop with fresh tokens. Use wait_for_stop_ms=0 for free-running firmware/serial capture.',{...stopped,wait_for_stop_ms:{type:'integer',minimum:0,maximum:30000}},['session_id','stop_id']),
    tool('wait','Wait up to 30 seconds for an observed stopped state without changing execution. after_stop_id excludes an earlier stop. A timeout is not a breakpoint hit.',{session_id:session,after_stop_id:{type:'integer',minimum:0},timeout_ms:{type:'integer',minimum:0,maximum:30000}},['session_id']),
    tool('snapshot','Preferred inspection after each stop: read a coherent stack, scopes, bounded variables and optional expressions together. Both current tokens are required. Discards the whole result if execution moves. Unsupported expressions return explicit per-expression errors without losing valid locals; AVR adapters may only resolve symbol names. Evaluation can have target-side effects.',{...stopped,expressions:{type:'array',items:{type:'string'},maxItems:8}},['session_id','stop_id']),
    tool('start','Start the F5 twin debugger on a project ELF, stopping at main. Renode supports an optional exact-device silicon revision. Existing explicit QEMU choices are preserved. Inspect status to prove a breakpoint hit. Refuses to replace an active session.',{program:{type:'string'},board:{type:'string'},revision:{type:'integer',minimum:0,maximum:15}},['program']),
    tool('breakpoints','List shared UI breakpoints and each live session adapter binding, including pending/verified state, resolved line and diagnostic message. Wait for a verified binding before continuing; only an observed stop proves a hit.'),
    tool('add_breakpoint','Add a source breakpoint to the VS Code UI without replacing human breakpoints. Wait for its per-session verified binding; only a fresh matching stop proves a hit. Hit syntax is adapter-specific: >=N selects the Nth-or-later visit in the reviewed cppdbg/MPLAB handlers, but target/tool limits may reject skipped-hit counts.',{path:{type:'string'},line:{type:'integer',minimum:1},condition:{type:'string'},hit_condition:{type:'string'}},['path','line']),
    tool('add_function_breakpoint','Add a shared VS Code function breakpoint without replacing manual breakpoints. Read per-session bindings and wait for verified before continuing; only an observed stop proves a hit.',{function_name:{type:'string',maxLength:256},condition:{type:'string'},hit_condition:{type:'string'}},['function_name']),
    tool('data_breakpoint_info','Ask the adapter whether an already inspected variable or evaluated expression can be watched. Supply either variables_reference and name, or frame_id and expression. A null data_id is explicit unsupported evidence. IDs are scoped to this session/inspection.',{...stopped,variables_reference:integer,name:{type:'string'},frame_id:integer,expression:{type:'string'}},['session_id','stop_id']),
    tool('add_data_breakpoint','Watch a data_id returned by data_breakpoint_info at this stop. Uses PP Target Breakpoints, preserving native UI data breakpoints. Wait for a verified binding; an observed matching stop proves a hit.',{...stopped,data_id:{type:'string'},access_type:{type:'string',enum:['read','write','readWrite']},condition:{type:'string'},hit_condition:{type:'string'}},['session_id','stop_id','data_id','access_type']),
    tool('add_instruction_breakpoint','Break at an instruction address returned by disassemble at this stop. Uses PP Target Breakpoints and preserves native UI instruction breakpoints. Requires adapter support and a verified binding before continue.',{...stopped,instruction_reference:{type:'string'},condition:{type:'string'},hit_condition:{type:'string'}},['session_id','stop_id','instruction_reference']),
    tool('set_target_breakpoint','Enable or disable one PP instruction/data breakpoint in its stopped session.',{...stopped,id:{type:'string'},enabled:{type:'boolean'}},['session_id','stop_id','id','enabled']),
    tool('sync_target_breakpoints','Resend PP and observed native instruction/data lists after a failed update. Preserves native entries and reports binding verification separately from synchronization.',{...stopped},['session_id','stop_id']),
    tool('remove_breakpoint','Remove exactly one known breakpoint ID. PP instruction/data entries also require their current stopped session_id and stop_id.',{id:{type:'string'},...stopped},['id']),
    tool('threads','Read threads in a known shared debug session.',{session_id:session},['session_id']),
    tool('stack','Read a bounded call stack. Returns frame IDs valid only at this stop_id.',{...stopped,thread_id:integer,start_frame:integer,limit:{type:'integer',minimum:1,maximum:50}},['session_id','stop_id']),
    tool('scopes','Read locals/register scope references for a frame returned by stack.',{...stopped,frame_id:integer},['session_id','stop_id','frame_id']),
    tool('variables','Read up to 100 locals, registers, watches or child variables from a known reference. No stale references from previous stops.',{...stopped,variables_reference:integer,start:integer,limit:{type:'integer',minimum:1,maximum:100}},['session_id','stop_id','variables_reference']),
    tool('evaluate','Evaluate a runtime debugger expression in a known frame. AVR adapters may only resolve ELF symbols: device-header macros and enum constants such as *_bm and *_gc are not runtime variables; inspect their source definitions instead. Prefer snapshot/variables for inspection. Expressions may have target-side effects. Debugger console commands are refused.',{...stopped,frame_id:integer,expression:{type:'string'}},['session_id','stop_id','frame_id','expression']),
    tool('set_variable','Set one previously inspected variable using adapter support, then inspect it to verify. May change target firmware behavior.',{...stopped,variables_reference:integer,name:{type:'string'},value:{type:'string'}},['session_id','stop_id','variables_reference','name','value']),
    tool('set_expression','Set an expression already evaluated in this frame at the current stop, when the adapter supports it. Changes target state. Refresh stack/scopes/evaluation afterward and verify readback; previous inspection handles are invalidated.',{...stopped,frame_id:integer,expression:{type:'string'},value:{type:'string'}},['session_id','stop_id','frame_id','expression','value']),
    tool('read_memory','Read at most 4096 bytes through DAP; reports unreadable bytes without filling them with zeros. Requires adapter support.',{...stopped,memory_reference:{type:'string'},offset:{type:'integer',minimum:-65536,maximum:65536},count:{type:'integer',minimum:1,maximum:4096}},['session_id','stop_id','memory_reference','count']),
    tool('disassemble','Read at most 100 instructions through DAP when supported.',{...stopped,memory_reference:{type:'string'},count:{type:'integer',minimum:1,maximum:100}},['session_id','stop_id','memory_reference']),
    tool('control','Pause, continue, step over/in/out, restart, stop, or detach a shared debug session. Detach is only for owned hardware with adapter terminateDebuggee selection: it requests no target termination and verifies debugger release. Independent evidence is still required to prove target execution. Continue/steps/restart require the current stopped stop_id. Restart requires adapter support, may reprogram the current ELF, and must be verified by inspecting the resulting stop. Omit granularity except for steps. Hardware source steps may need a free breakpoint slot.',{...stopped,thread_id:integer,action:{type:'string',enum:['pause','continue','next','stepIn','stepOut','restart','stop','detach']},granularity:{type:'string',enum:['statement','instruction'],description:'Only for next/stepIn/stepOut.'}},['session_id','action']),
];

function bounded(value:unknown,min:number,max:number,fallback?:number):number{
    if(value===undefined&&fallback!==undefined)return fallback;
    if(typeof value!=='number'||!Number.isInteger(value)||value<min||value>max)throw new Error(`Expected integer ${min}..${max}.`);
    return value;
}
function expression(value:unknown):string{
    if(typeof value!=='string'||!value.trim()||value.length>1024||/[\r\n;`]/.test(value)||/^\s*-(?:exec|interpreter)\b/i.test(value))throw new Error('Use a bounded expression, not debugger/console commands.');
    return value;
}
function owned(s:vscode.DebugSession):boolean{
    return (isMiDebugType(s.type)&&s.configuration.ppTwin?.target==='simulator')||
        ([hardwareType,'mplab-core-da'].includes(s.type)&&s.configuration.ppHardware?.target==='physical');
}
export class DebugTools implements vscode.Disposable{
    private records=new Map<string,RecordState>();
    private createdBreakpoints=new Set<string>();
    private disposables:vscode.Disposable[]=[];
    constructor(private resolve:(path:string)=>Promise<string>){
        liveTools.add(this);
        for(const type of ['cppdbg',PP_MI_DEBUG_TYPE,hardwareType,'mplab-core-da'])this.disposables.push(vscode.debug.registerDebugAdapterTrackerFactory(type,{
            createDebugAdapterTracker:session=>{
                if(!owned(session))return;
                const r=this.record(session);
                const pending=new Map<number,{state:State;stopId:number}>();
                const writes=new Set<number>();let writeState:{state:State;stopId:number}|undefined;
                const breakpointRequests=new Map<number,{group:string;rows:any[];keys:string[]}>();
                const breakpointVersions=new Map<string,number>();
                return {
                    onDidSendMessage:message=>{
                        if(r.state==='ended')return;
                        targetsFor(session.id).onResponse(message);targetsFor(session.id).onEvent(message);
                        if(message.type==='response'&&breakpointRequests.has(message.request_seq)){
                            const request=breakpointRequests.get(message.request_seq)!;breakpointRequests.delete(message.request_seq);
                            if(breakpointVersions.get(request.group)===message.request_seq)request.rows.forEach((row,i)=>{const bound=message.body?.breakpoints?.[i];r.bindings.set(request.keys[i],{...row,pending:false,
                                verified:!row.settings_error&&message.success===true&&bound?.verified===true,adapter_id:bound?.id,line:bound?.line??row.line,message:row.settings_error??bound?.message??message.message});});
                        }
                        if(message.type==='response'&&message.command==='initialize'&&message.success)r.capabilities=message.body||{};
                        if(message.type==='response'&&pending.has(message.request_seq)){
                            const previous=pending.get(message.request_seq)!;pending.delete(message.request_seq);
                            if(writes.delete(message.request_seq)){
                                if(!writes.size&&writeState&&r.state==='busy'&&r.stopId===writeState.stopId)r.state=writeState.state;
                                if(!writes.size)writeState=undefined;
                            }else if(!message.success&&r.state==='busy'&&r.stopId===previous.stopId)r.state=previous.state;
                            else if(message.success&&message.command==='continue'&&r.state==='busy'){r.state='running';r.hitIds=undefined;}
                        }
                        if(message.type!=='event')return;
                        if(message.event==='capabilities')r.capabilities={...r.capabilities,...message.body?.capabilities};
                        if(message.event==='invalidated')this.invalidateInspection(r);
                        if(message.event==='breakpoint'){
                            const bp=message.body?.breakpoint;
                            for(const value of r.bindings.values())if(bp?.id!==undefined&&bp.id===value.adapter_id){value.verified=!value.settings_error&&message.body?.reason!=='removed'&&bp.verified===true;value.line=bp.line??value.line;value.message=value.settings_error??bp.message;}
                        }
                        if(message.event==='stopped'){
                            r.state='stopped';r.stopId++;r.thread=message.body?.threadId;r.reason=message.body?.reason;
                            r.hitIds=Array.isArray(message.body?.hitBreakpointIds)?[...new Set<number>(message.body.hitBreakpointIds.filter((id:unknown)=>typeof id==='number'&&Number.isInteger(id)&&id>=-(2**31)&&id<2**31))]:undefined;
                            this.invalidateInspection(r);
                        }else if(message.event==='continued'){r.state='running';r.hitIds=undefined;}
                        else if(message.event==='terminated'||message.event==='exited'){r.state='ended';r.hitIds=undefined;targetSets.delete(session.id);for(const fn of targetChanges)fn();}
                    },
                    onWillReceiveMessage:message=>{
                        if(r.state==='ended')return;
                        targetsFor(session.id).onRequest(message);
                        if(message.type==='request'&&(message.command==='setFunctionBreakpoints'||message.command==='setBreakpoints'&&typeof message.arguments?.source?.path==='string')){
                            const isFunction=message.command==='setFunctionBreakpoints',source=message.arguments?.source?.path;
                            const group=isFunction?'function':'source:'+sourceKey(source);
                            const rows=(message.arguments.breakpoints??[]).map((bp:any)=>({group,kind:isFunction?'function':'source',...(isFunction?{function_name:bp.name,settings_error:functionSettingsError(session.type,bp.condition,bp.hitCondition)}:{source,line:bp.line}),
                                ui_ids:vscode.debug.breakpoints.filter(b=>(isFunction?b instanceof vscode.FunctionBreakpoint&&b.functionName===bp.name:b instanceof vscode.SourceBreakpoint&&sourceKey(b.location.uri.fsPath)===sourceKey(source)&&b.location.range.start.line+1===bp.line)&&
                                    (b.condition??'')===(bp.condition??'')&&(b.hitCondition??'')===(bp.hitCondition??'')&&(b.logMessage??'')===(bp.logMessage??'')).map(b=>b.id)}));
                            for(const [k,value] of r.bindings)if(value.group===group)r.bindings.delete(k);
                            const keys=rows.map((_:any,i:number)=>group+':'+message.seq+':'+i);
                            rows.forEach((row:any,i:number)=>r.bindings.set(keys[i],{...row,pending:true,verified:false}));
                            breakpointVersions.set(group,message.seq);breakpointRequests.set(message.seq,{group,rows,keys});
                        }
                        if(message.type==='request'&&['continue','next','stepIn','stepOut','restart','setVariable','setExpression','writeMemory'].includes(message.command)){
                            if(['setVariable','setExpression','writeMemory'].includes(message.command)){
                                if(!writes.size)writeState={state:r.state,stopId:r.stopId};writes.add(message.seq);this.invalidateInspection(r);
                            }
                            pending.set(message.seq,{state:r.state,stopId:r.stopId});r.state='busy';
                        }
                    },
                    onExit:()=>{r.state='ended';this.invalidateInspection(r);},
                    onError:()=>{r.state='ended';this.invalidateInspection(r);},
                };
            },
        }));
        this.disposables.push(vscode.debug.onDidStartDebugSession(s=>{if(owned(s))this.record(s);}));
        this.disposables.push(vscode.debug.onDidTerminateDebugSession(s=>{const r=this.records.get(s.id);if(r){r.state='ended';this.invalidateInspection(r);}targetSets.delete(s.id);for(const fn of targetChanges)fn();}));
        const current=vscode.debug.activeDebugSession;
        if(current&&owned(current))this.record(current); // Unknown running state until observed; do not invent a stop.
    }
    private record(session:vscode.DebugSession):RecordState{
        let r=this.records.get(session.id);
        if(!r){r={session,state:'starting',stopId:0,capabilities:{},inspectionEpoch:0,frames:new Set(),refs:new Set(),registerFrames:new Map(),names:new Map(),expressions:new Map(),bindings:new Map(),instructions:new Set(),dataInfo:new Map()};this.records.set(session.id,r);targetsFor(session.id);}
        return r;
    }
    private invalidateInspection(r:RecordState){r.inspectionEpoch++;r.frames.clear();r.refs.clear();r.registerFrames.clear();r.names.clear();r.expressions.clear();r.instructions.clear();r.dataInfo.clear();}
    private status(){
        const active=vscode.debug.activeDebugSession,record=active&&this.records.get(active.id);
        return {hardware_host:hardwareStatus(),current_stop:record?.state==='stopped'&&this.available(record)?{session_id:record.session.id,stop_id:record.stopId,thread_id:record.thread,reason:record.reason,...(record.hitIds?{hit_breakpoint_ids:[...record.hitIds]}:{})}:undefined,
            sessions:[...this.records.values()].sort((a,b)=>Number(b.session.id===active?.id)-Number(a.session.id===active?.id)||Number(a.state==='ended')-Number(b.state==='ended')).map(r=>({session_id:r.session.id,name:r.session.name,state:r.state==='ended'||this.available(r)?r.state:'unknown',
            stop_id:r.stopId,thread_id:r.thread,reason:r.reason,...(r.state==='stopped'&&this.available(r)&&r.hitIds?{hit_breakpoint_ids:[...r.hitIds]}:{}),capabilities:r.capabilities,
            function_breakpoint_settings:isMiDebugType(r.session.type)?{conditions:false,hit_counts:false,detail:functionSettingsError('cppdbg','condition',undefined)}:{conditions:r.capabilities.supportsConditionalBreakpoints===true,hit_counts:r.capabilities.supportsHitConditionalBreakpoints===true},
            data_breakpoint_settings:isMiDebugType(r.session.type)?{conditions:false,hit_counts:false,detail:'The reviewed MIEngine data handler does not implement conditions or hit counts.'}:{conditions:r.capabilities.supportsConditionalBreakpoints===true,
                hit_counts:r.session.configuration.device==='PIC32CM5164JH01048'&&r.session.type===hardwareType?false:r.capabilities.supportsHitConditionalBreakpoints===true,
                ...(r.session.configuration.device==='PIC32CM5164JH01048'&&r.session.type===hardwareType?{detail:'The reviewed MPLAB data-breakpoint handler ignores hitCondition. A write watchpoint does not qualify hit counts.'}:{})},
            adapter_type:r.session.type,mi_adapter:r.session.configuration.ppTwin?.miAdapter,
            target:r.session.configuration.ppHardware?.target==='physical'?'physical':'simulator',device:r.session.configuration.device,
            engine:r.session.configuration.ppTwin?.engine,board:r.session.configuration.ppTwin?.board,revision:r.session.configuration.ppTwin?.revision,
            restart_supported:!!r.capabilities.supportsRestartRequest||r.session.configuration.ppTwin?.engine==='renode'})),
            active_session:vscode.debug.activeDebugSession?.id,
            active_controllable:!!record&&record.state!=='ended'&&owned(record.session)&&this.available(record),
            adapters:vscode.extensions.all.flatMap(e=>(e.packageJSON.contributes?.debuggers||[]).map((d:{type:string;label?:string})=>({type:d.type,label:d.label,extension:e.id}))),
            scope:'Shared PP simulator sessions and explicitly launched MPLAB hardware sessions. Other sessions remain manual.'};
    }
    private available(r:RecordState):boolean{
        if(r.session.type!==hardwareType)return true;
        const host=hardwareStatus();return host.state==='connected'&&host.generation===r.session.configuration.ppHardware?.generation;
    }
    private target(a:Args,stopped=false):RecordState{
        const r=this.records.get(String(a.session_id));
        if(!r||r.state==='ended'||!this.available(r))throw new Error('Choose a live PP simulator or hardware session_id from debug_status.');
        if(stopped&&(r.state!=='stopped'||a.stop_id!==r.stopId))throw new Error('Debugger moved or is running. Refresh debug_status and use its stopped stop_id.');
        return r;
    }
    private async request(r:RecordState,command:string,args:Args,moves=false):Promise<any>{
        let timer:ReturnType<typeof setTimeout>|undefined;
        const stopId=r.stopId,epoch=r.inspectionEpoch,write=['setVariable','setExpression','writeMemory'].includes(command),requiresStop=!moves&&['stackTrace','scopes','variables','evaluate','setVariable','setExpression','readMemory','disassemble','dataBreakpointInfo','setInstructionBreakpoints','setDataBreakpoints'].includes(command);
        try{
            const value=await Promise.race([r.session.customRequest(command,args),new Promise((_,reject)=>{timer=setTimeout(()=>reject(new Error('Debugger request timed out; inspect status before retrying.')),15000);})]);
            if(requiresStop&&(!this.available(r)||r.state!=='stopped'||r.stopId!==stopId||!write&&r.inspectionEpoch!==epoch))throw new Error('Debugger moved or inspection changed during the request; discard these references and refresh debug_status.');
            return value;
        }
        catch(error){if(r.session.type===hardwareType&&String(error).includes('timed out'))hardwareHost().fail('Hardware debugger request timed out: '+command);throw error;}
        finally{if(timer)clearTimeout(timer);}
    }
    private frame(r:RecordState,a:Args):number{
        const id=bounded(a.frame_id,0,2**31-1);if(!r.frames.has(id))throw new Error('Read stack at this stop before using frame_id.');return id;
    }
    private async waitForStop(r:RecordState,after:number,timeout:number){
        const deadline=Date.now()+timeout;
        while(this.available(r)&&r.state!=='ended'&&!(r.state==='stopped'&&r.stopId>after)&&Date.now()<deadline)await new Promise(resolve=>setTimeout(resolve,25));
        if(!this.available(r))throw new Error('Choose a live PP simulator or hardware session_id from debug_status; hardware connection was lost.');
        const observed=r.state==='stopped'&&r.stopId>after;
        return {...this.status(),observed_stop:observed,timed_out:!observed&&r.state!=='ended',waited_session:r.session.id,
            current_stop:observed?{session_id:r.session.id,stop_id:r.stopId,thread_id:r.thread,reason:r.reason,...(r.hitIds?{hit_breakpoint_ids:[...r.hitIds]}:{})}:undefined};
    }
    async call(name:string,a:Args):Promise<unknown>{
        if(!vscode.workspace.isTrusted)throw new Error('Trust the workspace before using debug tools.');
        if(name==='workspace_debug_status')return this.status();
        if(name==='workspace_debug_snapshot'){
            const r=this.target(a,true),expressions=a.expressions??[];
            const epoch=r.inspectionEpoch;
            if(!Array.isArray(expressions)||expressions.length>8)throw new Error('Supply at most eight expressions.');
            for(const value of expressions)expression(value);
            const stack=await this.call('workspace_debug_stack',{...a,limit:5}) as any;
            if(!stack.frames.length)throw new Error('The stopped session returned no stack frames.');
            const frame=stack.frames[0].id,scopes=await this.call('workspace_debug_scopes',{...a,frame_id:frame}) as any;
            const variables=[];
            for(const scope of scopes.scopes.filter((s:any)=>s.variablesReference&&!s.expensive).slice(0,2)){
                const value=await this.call('workspace_debug_variables',{...a,variables_reference:scope.variablesReference,limit:12}) as any;
                variables.push({scope:scope.name,variables:value.variables.map((v:any)=>({...v,value:String(v.value).slice(0,256)}))});
            }
            const values=[];
            for(const value of expressions){
                try{
                    const result=await this.call('workspace_debug_evaluate',{...a,frame_id:frame,expression:value}) as any;
                    values.push({expression:value,...result,result:String(result.result).slice(0,256)});
                }catch(error){
                    this.target(a,true);
                    const message=String((error as Error).message);
                    if(!/Failed to resolve expression|(?:unable|failed) to evaluate expression|No symbol .* in current context/i.test(message))throw error;
                    values.push({expression:value,error:message.slice(0,512)});
                }
            }
            this.target(a,true);
            if(r.inspectionEpoch!==epoch)throw Error('Debugger inspection changed during snapshot; refresh stack/scopes and try again.');
            return {current_stop:{session_id:r.session.id,stop_id:r.stopId,thread_id:r.thread},frames:stack.frames,scopes:scopes.scopes,variables,expressions:values};
        }
        if(name==='workspace_debug_wait')return this.waitForStop(this.target(a),bounded(a.after_stop_id,0,2**31-1,0),bounded(a.timeout_ms,0,30000,10000));
        if(name==='workspace_debug_resume'){
            const r=this.target(a,true),after=r.stopId,timeout=bounded(a.wait_for_stop_ms,0,30000,0);
            const result=await this.call('workspace_debug_control',{session_id:a.session_id,stop_id:a.stop_id,action:'continue'});
            return timeout?{requested:'continue',...await this.waitForStop(r,after,timeout)}:result;
        }
        if(name==='workspace_debug_start_hardware'){
            const cancellation=new AbortController();this.hardwareLaunches.add(cancellation);
            let host:ReturnType<typeof hardwareHost>|undefined,generation:number|undefined,timer:NodeJS.Timeout|undefined;
            const cancel=()=>{if(generation!==undefined)void host?.stop(false,generation);};
            cancellation.signal.addEventListener('abort',cancel,{once:true});
            try{
            if(vscode.debug.activeDebugSession)throw new Error('A debug session is active. Inspect it; do not replace it.');
            const program=await this.resolve(String(a.program)),stat=await fs.stat(program);
            cancellation.signal.throwIfAborted();
            if(!stat.isFile()||stat.size>64*1024*1024||!elfArch(program))throw new Error('Choose an Arm/AVR ELF under 64 MB.');
            for(const field of ['device','tool','serial'])if(typeof a[field]!=='string'||!String(a[field]).trim()||String(a[field]).length>128||/[\r\n${}]/.test(String(a[field])))throw new Error('Supply a literal '+field+' identifying the physical target.');
            if(!['UPDI','SWD','ICSP','JTAG','PDI','4-Wire JTAG','2-wire JTAG'].includes(String(a.interface)))throw new Error('Choose a supported hardware interface.');
            if(a.stop_on_entry!==undefined&&typeof a.stop_on_entry!=='boolean')throw new Error('stop_on_entry must be a boolean.');
            if(a.software_breakpoints!==undefined&&typeof a.software_breakpoints!=='boolean')throw new Error('software_breakpoints must be a boolean.');
            if(a.symbol_load_strategy!==undefined&&!['On-demand','Preprocess'].includes(String(a.symbol_load_strategy)))throw new Error('Choose On-demand or Preprocess for symbol_load_strategy.');
            const adapter=vscode.extensions.getExtension('microchip.mplab-core-da');
            if(!adapter)throw new Error('Install the official MPLAB Debug Adapter extension.');
            const folder=vscode.workspace.getWorkspaceFolder(vscode.Uri.file(program));
            host=hardwareHost();
            const config=await host.prepare({request:'launch',name:'PP: hardware '+a.device,
                program,device:a.device,tool:a.tool,serial:a.serial,interface:a.interface,stopOnEntry:a.stop_on_entry!==false,stopAtEntry:a.stop_on_entry!==false,
                ...(typeof a.software_breakpoints==='boolean'?{properties:{'debugoptions.useswbreakpoints':String(a.software_breakpoints)}}:{}),
                ...(a.symbol_load_strategy===undefined?{}:{symbolLoadStrategy:a.symbol_load_strategy}),
                ppHardware:{target:'physical'}},cancellation.signal);
            generation=config.ppHardware.generation;
            cancellation.signal.throwIfAborted();
                let started:boolean;
                let rejectCancel:(()=>void)|undefined;
                try{started=await Promise.race([vscode.debug.startDebugging(folder,config as vscode.DebugConfiguration,{suppressSaveBeforeStart:true}),new Promise<never>((_,reject)=>{timer=setTimeout(()=>reject(Error('Hardware launch timed out; its isolated worker will be released.')),60000);}),
                    new Promise<never>((_,reject)=>{rejectCancel=()=>reject(Error('Hardware launch was cancelled'));cancellation.signal.addEventListener('abort',rejectCancel,{once:true});if(cancellation.signal.aborted)rejectCancel();})]);}
                finally{if(rejectCancel)cancellation.signal.removeEventListener('abort',rejectCancel);}
                if(!started)await host.stop(false,generation);
                cancellation.signal.throwIfAborted();
                return {started,...this.status(),hardware_host:host.status(),note:'Physical programming/debug launch requested. Inspect stopped status; launch acceptance does not verify a breakpoint.'};
            }catch(e){if(generation!==undefined)await host?.stop(false,generation);throw e;}
            finally{if(timer)clearTimeout(timer);cancellation.signal.removeEventListener('abort',cancel);this.hardwareLaunches.delete(cancellation);}
        }
        if(name==='workspace_debug_start'){
            const generation=this.launchGeneration;
            if(vscode.debug.activeDebugSession)throw new Error('A debug session is active. Inspect it; do not replace it.');
            const program=await this.resolve(String(a.program));const stat=await fs.stat(program);
            if(!stat.isFile()||stat.size>64*1024*1024||!elfArch(program))throw new Error('Choose an Arm/AVR ELF under 64 MB.');
            const folder=vscode.workspace.getWorkspaceFolder(vscode.Uri.file(program));
            if(generation!==this.launchGeneration)throw Error('Debug launch was cancelled during preparation.');
            const owner=randomUUID();let started:boolean;
            beginPreparedDebugLaunch(owner);this.launches.add(owner);
            try{
                started=await vscode.debug.startDebugging(folder,{type:'twin',request:'launch',name:'AI Assistant: debug on twin',program,stopAtEntry:true,ppLaunchOwner:owner,
                    ...(typeof a.board==='string'?{board:a.board}:{}),...(a.revision===undefined?{}:{revision:bounded(a.revision,0,15)})},{suppressSaveBeforeStart:true});
                if(!started)await cancelPreparedDebugLaunch(owner);
            }catch(e){await cancelPreparedDebugLaunch(owner);throw e;}
            finally{this.launches.delete(owner);}
            return {started,...this.status(),error:started?undefined:debugLaunchError()||'Debugger launch was not accepted. Inspect the simulator log.',note:'Launch result only. Inspect stopped state before stack/variables; unsupported target features are not simulated.'};
        }
        if(name==='workspace_debug_breakpoints')return {total:vscode.debug.breakpoints.length,breakpoints:vscode.debug.breakpoints.slice(0,200).map(b=>({id:b.id,enabled:b.enabled,
            ...(b instanceof vscode.SourceBreakpoint?{kind:'source',path:b.location.uri.fsPath,line:b.location.range.start.line+1}:b instanceof vscode.FunctionBreakpoint?{kind:'function',function_name:b.functionName}:{}),
            condition:b.condition,hit_condition:b.hitCondition,
            bindings:[...this.records.values()].filter(r=>r.state!=='ended'&&this.available(r)).flatMap(r=>[...r.bindings.values()].filter(v=>v.ui_ids.includes(b.id)).map(v=>({session_id:r.session.id,...v})))})),
            target_breakpoints:[...targetSets].flatMap(([session_id,set])=>set.rows().map(row=>({session_id,...row}))),
            native_target_breakpoints:[...targetSets].flatMap(([session_id,set])=>set.manual().map(row=>({session_id,...row}))),
            target_synchronization:[...targetSets].flatMap(([session_id,set])=>set.synchronization().map(row=>({session_id,...row})))};
        if(['workspace_debug_add_breakpoint','workspace_debug_add_function_breakpoint','workspace_debug_remove_breakpoint'].includes(name)){
            if(vscode.debug.activeDebugSession&&!owned(vscode.debug.activeDebugSession))throw new Error('Active session is not a Peripheral Pretender simulator or explicitly launched hardware session.');
            if(name.endsWith('remove_breakpoint')){
                if([...targetSets.values()].some(set=>set.has(String(a.id)))){
                    const r=this.target(a,true),set=targetsFor(r.session.id);
                    return set.change(String(a.id),undefined,(command,args)=>{this.target(a,true);return this.request(r,command,args);});
                }
                const b=vscode.debug.breakpoints.find(b=>b.id===a.id);if(!b)throw new Error('Choose a breakpoint ID from debug_breakpoints.');
                this.createdBreakpoints.delete(b.id);
                vscode.debug.removeBreakpoints([b]);return {removed:b.id};
            }
            const current=vscode.debug.activeDebugSession,capabilities=current&&this.records.get(current.id)?.capabilities;
            if(a.condition!==undefined&&capabilities?.supportsConditionalBreakpoints===false)throw Error('Adapter does not advertise conditional breakpoint support.');
            if(a.hit_condition!==undefined&&capabilities?.supportsHitConditionalBreakpoints===false)throw Error('Adapter does not advertise hit-conditional breakpoint support.');
            if(name==='workspace_debug_add_function_breakpoint'){
                if(capabilities?.supportsFunctionBreakpoints===false)throw Error('Adapter does not advertise function breakpoint support.');
                const error=current&&functionSettingsError(current.type,a.condition,a.hit_condition);if(error)throw Error(error);
                const functionName=expression(a.function_name).trim();if(functionName.length>256||/[\x00-\x1f\x7f]/.test(functionName))throw Error('Use a bounded literal function name.');
                const b=new vscode.FunctionBreakpoint(functionName,true,typeof a.condition==='string'?expression(a.condition):undefined,typeof a.hit_condition==='string'?expression(a.hit_condition):undefined);
                this.createdBreakpoints.add(b.id);vscode.debug.addBreakpoints([b]);return {id:b.id,kind:'function',function_name:functionName,note:'Shared function breakpoint added. Wait for a verified binding in this session; an observed stop proves a hit.'};
            }
            const p=await this.resolve(String(a.path)),line=bounded(a.line,1,1000000);
            const doc=await vscode.workspace.openTextDocument(vscode.Uri.file(p));if(line>doc.lineCount)throw new Error('Breakpoint line is outside the file.');
            const b=new vscode.SourceBreakpoint(new vscode.Location(doc.uri,new vscode.Position(line-1,0)),true,
                typeof a.condition==='string'?expression(a.condition):undefined,typeof a.hit_condition==='string'?expression(a.hit_condition):undefined);
            this.createdBreakpoints.add(b.id);vscode.debug.addBreakpoints([b]);return {id:b.id,path:p,line,note:'Shared UI breakpoint added. Wait for debug_breakpoints bindings to show verified in this session before continuing; only an observed stop proves a hit.'};
        }
        const r=this.target(a,!['workspace_debug_threads','workspace_debug_control'].includes(name));
        if(name==='workspace_debug_data_breakpoint_info'){
            if(isMiDebugType(r.session.type)&&(a.condition!==undefined||a.hit_condition!==undefined))throw Error('The reviewed MIEngine data handler does not implement conditions or hit counts. Use a plain data watchpoint.');
            if(!r.capabilities.supportsDataBreakpoints)throw Error('Adapter does not advertise data breakpoint support.');
            let args:Args;
            if(a.variables_reference!==undefined){
                const ref=bounded(a.variables_reference,1,2**31-1);
                if(a.expression!==undefined||a.frame_id!==undefined||typeof a.name!=='string'||!r.refs.has(ref)||!r.names.get(ref)?.has(a.name))throw Error('Inspect this named variable before asking for data breakpoint info; use either a variable or an evaluated expression.');
                args={variablesReference:ref,name:a.name};
            }else{
                const frame=this.frame(r,a),input=expression(a.expression);
                if(a.name!==undefined||!r.expressions.get(frame)?.has(input))throw Error('Evaluate this expression in this frame before asking for data breakpoint info.');
                args={frameId:frame,name:input};
            }
            const value=await this.request(r,'dataBreakpointInfo',args),id=value.dataId;
            if(typeof id==='string'&&id.length)r.dataInfo.set(id,{...value,description:String(value.description??args.name)});
            return {stop_id:r.stopId,supported:typeof id==='string'&&id.length>0,data_id:id??null,description:value.description,access_types:value.accessTypes??['write'],can_persist:value.canPersist===true,
                note:'Eligibility only. An adapter ID, verified binding and an observed matching stop are separate requirements.'};
        }
        if(['workspace_debug_add_instruction_breakpoint','workspace_debug_add_data_breakpoint','workspace_debug_set_target_breakpoint','workspace_debug_sync_target_breakpoints'].includes(name)){
            const set=targetsFor(r.session.id),send=(command:string,args:Args)=>{this.target(a,true);return this.request(r,command,args);};
            if(name==='workspace_debug_set_target_breakpoint'){
                if(typeof a.enabled!=='boolean')throw Error('enabled must be a boolean.');return set.change(String(a.id),a.enabled,send);
            }
            if(name==='workspace_debug_sync_target_breakpoints')return {session_id:r.session.id,synchronization:await set.sync(send)};
            if(a.condition!==undefined&&r.capabilities.supportsConditionalBreakpoints!==true)throw Error('Adapter does not advertise conditional breakpoint support.');
            if(a.hit_condition!==undefined&&r.capabilities.supportsHitConditionalBreakpoints!==true)throw Error('Adapter does not advertise hit-conditional breakpoint support.');
            const settings={...(a.condition===undefined?{}:{condition:expression(a.condition)}),...(a.hit_condition===undefined?{}:{hitCondition:expression(a.hit_condition)})};
            if(name==='workspace_debug_add_instruction_breakpoint'){
                if(!r.capabilities.supportsInstructionBreakpoints)throw Error('Adapter does not advertise instruction breakpoint support.');
                const reference=expression(a.instruction_reference);if(!r.instructions.has(reference))throw Error('Disassemble this instruction at the current stop before adding a breakpoint.');
                return {session_id:r.session.id,...await set.add('instruction',{instructionReference:reference,offset:0,...settings},reference,send)};
            }
            if(isMiDebugType(r.session.type)&&(a.condition!==undefined||a.hit_condition!==undefined))throw Error('The reviewed MIEngine data handler does not implement conditions or hit counts. Use a plain data watchpoint.');
            if(!r.capabilities.supportsDataBreakpoints)throw Error('Adapter does not advertise data breakpoint support.');
            if(a.hit_condition!==undefined&&r.session.type===hardwareType&&r.session.configuration.device==='PIC32CM5164JH01048')throw Error('The reviewed MPLAB backend ignores data breakpoint hit counts. Use a plain watchpoint; hit-count acceptance remains unsupported by this handler.');
            const info=r.dataInfo.get(String(a.data_id));if(!info)throw Error('Read data_breakpoint_info at this stop before adding its data_id.');
            if(!(info.accessTypes??['write']).includes(a.access_type))throw Error('Choose an access_type returned by data_breakpoint_info.');
            return {session_id:r.session.id,...await set.add('data',{dataId:a.data_id,accessType:a.access_type,...settings},info.description,send)};
        }
        if(name==='workspace_debug_threads'){
            const value=await this.request(r,'threads',{});
            return {session_id:r.session.id,threads:(value.threads||[]).slice(0,50),total_threads:value.threads?.length||0};
        }
        if(name==='workspace_debug_stack'){
            const limit=bounded(a.limit,1,50,20);
            const value=await this.request(r,'stackTrace',{threadId:bounded(a.thread_id??r.thread,0,2**31-1),startFrame:bounded(a.start_frame,0,10000,0),levels:limit});
            const frames=(value.stackFrames||[]).slice(0,limit);for(const f of frames)r.frames.add(f.id);
            return {session_id:r.session.id,stop_id:r.stopId,frames,total_frames:value.totalFrames};
        }
        if(name==='workspace_debug_scopes'){
            const frame=this.frame(r,a),value=await this.request(r,'scopes',{frameId:frame});for(const s of value.scopes||[])if(s.variablesReference){r.refs.add(s.variablesReference);if(s.presentationHint==='registers'||/register/i.test(s.name))r.registerFrames.set(s.variablesReference,frame);}
            return {stop_id:r.stopId,scopes:(value.scopes||[]).slice(0,30)};
        }
        if(name==='workspace_debug_variables'||name==='workspace_debug_set_variable'){
            const ref=bounded(a.variables_reference,1,2**31-1);if(!r.refs.has(ref))throw new Error('Read scopes or parent variables at this stop first.');
            if(name.endsWith('set_variable')){
                if(typeof a.name!=='string'||!r.names.get(ref)?.has(a.name))throw new Error('Inspect this named variable before changing it.');
                const registerFrame=r.registerFrames.get(ref),registerBridge=isMiDebugType(r.session.type)&&registerFrame!==undefined&&!!r.capabilities.supportsSetExpression;
                if(!r.capabilities.supportsSetVariable&&!registerBridge)throw new Error('Adapter does not advertise setVariable support.');
                if(registerBridge&&!/^[A-Za-z_][A-Za-z0-9_]*$/.test(a.name))throw Error('Register expression bridge requires an inspected literal register name.');
                const command=registerBridge?'setExpression':'setVariable';
                const result=await this.request(r,command,registerBridge?{expression:'$'+a.name,frameId:registerFrame,value:expression(a.value)}:{variablesReference:ref,name:a.name,value:expression(a.value)});this.invalidateInspection(r);
                return {stop_id:r.stopId,...result,backend_request:command,...(registerBridge?{register_expression:'$'+a.name}:{}),inspection_invalidated:true,note:'Adapter response. Refresh stack/scopes and read back the value; earlier inspection handles were invalidated.'};
            }
            const start=bounded(a.start,0,100000,0),limit=bounded(a.limit,1,100,50),paging=!!r.capabilities.supportsVariablePaging;
            const value=await this.request(r,'variables',{variablesReference:ref,...(paging?{start,count:limit}:{})});
            const variables=(value.variables||[]).slice(paging?0:start,(paging?0:start)+limit).map((v:any)=>({...v,value:String(v.value).slice(0,2048)}));
            for(const v of variables){if(v.variablesReference){r.refs.add(v.variablesReference);if(r.registerFrames.has(ref))r.registerFrames.set(v.variablesReference,r.registerFrames.get(ref)!);}if(!r.names.has(ref))r.names.set(ref,new Set());r.names.get(ref)!.add(v.name);}
            return {stop_id:r.stopId,variables,paging_supported:!!r.capabilities.supportsVariablePaging};
        }
        if(name==='workspace_debug_evaluate'){
            const input=expression(a.expression),frame=this.frame(r,a),value=await this.request(r,'evaluate',{expression:input,frameId:frame,context:'watch'});
            if(value.variablesReference)r.refs.add(value.variablesReference);
            if(!r.expressions.has(frame))r.expressions.set(frame,new Set());r.expressions.get(frame)!.add(input);
            return {stop_id:r.stopId,...value,result:String(value.result).slice(0,4096)};
        }
        if(name==='workspace_debug_set_expression'){
            if(!r.capabilities.supportsSetExpression)throw Error('Adapter does not advertise setExpression support.');
            const input=expression(a.expression),frame=this.frame(r,a);
            if(!r.expressions.get(frame)?.has(input))throw Error('Evaluate this expression in this frame before changing it.');
            const result=await this.request(r,'setExpression',{expression:input,value:expression(a.value),frameId:frame});this.invalidateInspection(r);
            return {stop_id:r.stopId,...result,inspection_invalidated:true,note:'Adapter response. Refresh the stack and evaluate/read memory to verify; earlier inspection handles were invalidated.'};
        }
        if(name==='workspace_debug_read_memory'){
            if(!r.capabilities.supportsReadMemoryRequest)throw new Error('Adapter does not advertise readMemory support.');
            const count=bounded(a.count,1,4096);
            const value=await this.request(r,'readMemory',{memoryReference:expression(a.memory_reference),offset:bounded(a.offset,-65536,65536,0),count});
            const bytes=value.data?Buffer.from(String(value.data),'base64').subarray(0,count):undefined;
            return {stop_id:r.stopId,address:value.address,data_base64:bytes?.toString('base64'),returned_bytes:bytes?.length||0,unreadable_bytes:value.unreadableBytes??null};
        }
        if(name==='workspace_debug_disassemble'){
            if(!r.capabilities.supportsDisassembleRequest)throw new Error('Adapter does not advertise disassemble support.');
            const value=await this.request(r,'disassemble',{memoryReference:expression(a.memory_reference),instructionCount:bounded(a.count,1,100,20)});
            const instructions=(value.instructions||[]).slice(0,100);for(const i of instructions)if(typeof i.address==='string'&&i.presentationHint!=='invalid')r.instructions.add(i.address);
            return {stop_id:r.stopId,instructions};
        }
        if(name==='workspace_debug_control'){
            if(a.action==='detach'){
                if(r.session.type!==hardwareType)throw new Error('Detach requires a live PP-owned hardware session.');
                if(r.capabilities.supportTerminateDebuggee!==true)throw new Error('Adapter does not advertise terminateDebuggee selection; detach is unavailable.');
                const host=hardwareHost(),generation=r.session.configuration.ppHardware?.generation;
                let timer:NodeJS.Timeout|undefined;
                try{
                    await Promise.race([r.session.customRequest('disconnect',{terminateDebuggee:false,restart:false}),
                        new Promise<never>((_,reject)=>{timer=setTimeout(()=>reject(Error('Hardware detach response timed out')),30000);})]);
                }finally{
                    if(timer)clearTimeout(timer);
                    await host.stop(false,generation);
                }
                const deadline=Date.now()+10000;
                while(vscode.debug.activeDebugSession?.id===r.session.id&&Date.now()<deadline)await new Promise(resolve=>setTimeout(resolve,25));
                const state=host.status();
                if(vscode.debug.activeDebugSession||state.generation!==generation||state.state!=='idle'||
                   state.process_guard?.stopped!==true||state.process_guard.observed_processes!==0)
                    throw new Error('Hardware detach release is unconfirmed; inspect debug_status before continuing.');
                return {requested:'detach',...this.status(),hardware_host:state,target_execution:'not_verified',
                    note:'Debugger released without requesting target termination. Verify target execution through UART or another independent observation.'};
            }
            if(a.action==='stop'){
                if(r.session.type===hardwareType){
                    let timer:NodeJS.Timeout|undefined;
                    try{await Promise.race([vscode.debug.stopDebugging(r.session),new Promise(resolve=>{timer=setTimeout(resolve,10000);})]);}
                    finally{if(timer)clearTimeout(timer);await hardwareHost().stop(false,r.session.configuration.ppHardware?.generation);}
                }else await vscode.debug.stopDebugging(r.session);
                return {requested:'stop',...this.status(),note:'Debug session ending requested; target run/reset behavior is adapter-dependent.'};
            }
            if(!['pause','continue','next','stepIn','stepOut','restart'].includes(String(a.action)))throw new Error('Unsupported debug control action.');
            const renodeRestart=a.action==='restart'&&r.session.configuration.ppTwin?.engine==='renode';
            if(a.action==='restart'&&!r.capabilities.supportsRestartRequest&&!renodeRestart)throw Error('Adapter does not advertise restart support.');
            if(a.action!=='pause'){
                if(a.stop_id===undefined)throw new Error(`stop_id is required for ${a.action}. Current session ${r.session.id} is ${r.state} with stop_id ${r.stopId}. Refresh debug_status and copy both session_id and stop_id; omit granularity for continue.`);
                this.target(a,true);
            }
            if(a.granularity!==undefined&&(!['next','stepIn','stepOut'].includes(String(a.action))||!['statement','instruction'].includes(String(a.granularity))||!r.capabilities.supportsSteppingGranularity))throw new Error('Step granularity requires a stepping action and adapter support.');
            if(a.action==='continue'){
                if(targetsFor(r.session.id).blocked())throw Error('PP target breakpoints are pending, unverified or unsynchronized. Read debug_breakpoints, fix/remove the entry and sync_target_breakpoints before continuing.');
                const unverified=vscode.debug.breakpoints.filter(b=>b.enabled&&this.createdBreakpoints.has(b.id)&&
                    ![...r.bindings.values()].some(v=>v.ui_ids.includes(b.id)&&v.verified&&!v.pending));
                if(unverified.length)throw Error('Assistant-created breakpoints are not verified in this session. Read debug_breakpoints, wait for a verified binding, or remove the breakpoint before continuing.');
            }
            let thread=a.thread_id??r.thread;
            if(thread===undefined&&a.action==='pause'){
                const value=await this.request(r,'threads',{}),threads=value.threads||[];
                if(threads.length!==1)throw new Error('Read debug_threads and choose a thread_id before pausing this multi-thread session.');
                thread=threads[0].id;
            }
            const previous=r.state;r.state='busy';let restartReceipt:unknown;
            try{
                if(renodeRestart){
                    // The validated launch identifies this as Renode. These
                    // fixed internal commands never accept user console text.
                    // A temporary entry breakpoint gives an observed new stop.
                    const repl=(text:string)=>this.request(r,'evaluate',{expression:'-exec '+text,context:'repl'},true);
                    let temporary:string|undefined;
                    try{
                        const before=await repl('monitor cpu PC');
                        await repl('monitor pause');
                        await repl('monitor machine Reset');
                        await repl('monitor cpu ExecutionMode SingleStep');
                        await repl('monitor start');
                        const reset=await repl('monitor cpu PC');
                        await repl('maintenance flush register-cache');
                        const refreshed=await repl('p/x $pc');
                        restartReceipt={before:before.result,after_reset:reset.result,gdb_pc:refreshed.result};
                        const inserted=await repl('tbreak main');temporary=String(inserted.result).match(/Temporary breakpoint (\d+)/i)?.[1];
                        await this.request(r,'continue',{threadId:bounded(thread,0,2**31-1)});
                    }catch(e){
                        if(temporary)try{await repl('delete '+temporary);}catch{}
                        r.state='unknown';r.frames.clear();r.refs.clear();r.names.clear();throw e;
                    }
                }else await this.request(r,String(a.action),a.action==='restart'?{}:{threadId:bounded(thread,0,2**31-1),...(a.granularity?{granularity:a.granularity}:{})});
            }
            catch(error){if(r.state==='busy')r.state=String(error).includes('timed out')?'unknown':previous;throw error;}
            return {requested:a.action,...this.status(),restart_receipt:restartReceipt,note:'Request accepted; inspect status for the resulting stop.'};
        }
        throw new Error('Unknown debug tool.');
    }
    private launches=new Set<string>();
    private hardwareLaunches=new Set<AbortController>();
    private launchGeneration=0;
    cancelLaunches(){this.launchGeneration++;for(const owner of this.launches)void cancelPreparedDebugLaunch(owner).catch(()=>{});for(const launch of this.hardwareLaunches)launch.abort();}
    dispose(){this.cancelLaunches();liveTools.delete(this);for(const d of this.disposables)d.dispose();this.records.clear();}
}

/** The stable VS Code API cannot create instruction/data breakpoint objects.
 * Keep those session-scoped entries visible and controllable in a PP view. */
export function registerTargetBreakpointView(context:vscode.ExtensionContext){
    type Item={session_id:string;id:string;kind:string;enabled:boolean;description:string;binding:any};
    const updates=new vscode.EventEmitter<Item|undefined|void>();
    const refresh=()=>updates.fire();targetChanges.add(refresh);
    const items=():Item[]=>[...targetSets].flatMap(([session_id,set])=>set.rows().map(row=>({session_id,...row})));
    context.subscriptions.push(updates,{dispose:()=>targetChanges.delete(refresh)},vscode.window.registerTreeDataProvider<Item>('peripheralPretender.targetBreakpoints',{
        onDidChangeTreeData:updates.event,getChildren:()=>items(),getTreeItem:item=>{
            const tree=new vscode.TreeItem(item.description);tree.id=item.session_id+':'+item.id;tree.contextValue='ppTargetBreakpoint';
            tree.description=item.kind+(item.enabled?(item.binding.pending?' · pending':item.binding.verified?' · verified':' · unverified'):' · disabled');
            tree.tooltip=`Session ${item.session_id}\n${item.binding.message??'Session-scoped PP breakpoint. Native VS Code breakpoint lists are preserved.'}`;
            tree.iconPath=new vscode.ThemeIcon(item.enabled?(item.binding.verified?'debug-breakpoint':'debug-breakpoint-unverified'):'debug-breakpoint-disabled');return tree;
        }
    }));
    const act=async(action:string,input?:Item)=>{
        try{
            let item=input;
            if(action!=='sync'&&!item){const choices=items().map(row=>({label:row.description,description:row.kind,item:row}));item=(await vscode.window.showQuickPick(choices,{placeHolder:'Choose a PP target breakpoint'}))?.item;if(!item)return;}
            for(const tools of liveTools){
                const status=await tools.call('workspace_debug_status',{}) as any,current=status.current_stop;
                if(!current||item&&current.session_id!==item.session_id)continue;
                if(action==='sync')await tools.call('workspace_debug_sync_target_breakpoints',current);
                else if(action==='remove')await tools.call('workspace_debug_remove_breakpoint',{...current,id:item!.id});
                else await tools.call('workspace_debug_set_target_breakpoint',{...current,id:item!.id,enabled:!item!.enabled});
                return;
            }
            throw Error('Pause the matching PP debug session before changing its target breakpoints.');
        }catch(error){void vscode.window.showErrorMessage(String(error));}
    };
    for(const [suffix,action] of [['toggleTargetBreakpoint','toggle'],['removeTargetBreakpoint','remove'],['syncTargetBreakpoints','sync']])context.subscriptions.push(vscode.commands.registerCommand('peripheralPretender.'+suffix,(item?:Item)=>act(action,item)));
}
