/* Reusable build -> program -> physical UART -> debugger evidence workflow. */
import * as fs from 'fs/promises';
import {constants} from 'fs';
import * as path from 'path';
import {createHash,randomUUID} from 'crypto';
import {checkTranscript,CaptureHandle,SerialConfig,startSerialCapture,serialByteLimit} from './serial-capture';
import {planSimulation,simulationRequest} from './firmware-simulation';
import {acquisitionPlan,challenge,checkChallenge,releasedState,delay,validateAcquisitionEvidence} from './firmware-acquisition';
import {qualificationFreeze} from './firmware-freeze';

type Args=Record<string,any>;
interface Dependencies {
    resolve(input:string):Promise<string>;
    task(label:string,taskId?:string):Promise<unknown>;
    build(label:string,signal:AbortSignal,timeout:number,taskId?:string):Promise<Args>;
    debug(name:string,args:Args):Promise<any>;
    dirty():boolean;
    busy?():boolean;
    waitForIdle?:(signal:AbortSignal)=>Promise<void>;
    capture?:(config:SerialConfig,signal:AbortSignal)=>CaptureHandle;
    simulationPlan?:(config:Args)=>Promise<Args>;
    simulate?:(request:Args,signal:AbortSignal)=>Promise<Args>;
}
const hash=(data:string|Buffer)=>createHash('sha256').update(data).digest('hex');
export const MAX_FIRMWARE_CASES=128;
function integer(value:unknown,min:number,max:number,fallback:number):number{
    const n=value??fallback;if(typeof n!=='number'||!Number.isInteger(n)||n<min||n>max)throw Error(`Expected integer ${min}..${max}`);return n;
}
function literal(value:unknown,name:string,max=256):string{
    if(typeof value!=='string'||!value.trim()||value.length>max||/[\r\n]/.test(value))throw Error('Supply a bounded '+name);return value;
}
function lines(value:unknown,name:string,required=false):string[]{
    if(value===undefined&&!required)return [];
    if(!Array.isArray(value)||value.length>64||(required&&!value.length))throw Error('Supply '+name+' as up to 64 complete lines');
    const result=value.map(v=>literal(v,name,512));if(new Set(result).size!==result.length)throw Error(name+' must contain unique lines');return result;
}
export class FirmwareWorkflow {
    private controller?:AbortController;
    private suiteController?:AbortController;
    get running(){return !!(this.controller||this.suiteController);}
    constructor(private deps:Dependencies){}
    stop(){this.suiteController?.abort();this.controller?.abort();}
    async suitePlan(input='.pp/peripheral-suite.json',selected?:unknown,resumeReport?:unknown){
        const configPath=await this.deps.resolve(input),stat=await fs.stat(configPath);
        if(!stat.isFile()||stat.size>65536)throw Error('Firmware suite must be a file under 64 KiB');
        const text=await fs.readFile(configPath,'utf8'),c=JSON.parse(text);
        for(const key of Object.keys(c))if(!['version','board','device','serial','engine','cases','gaps'].includes(key))throw Error('Unknown suite field: '+key);
        if(c.version!==1||!Array.isArray(c.cases)||!c.cases.length||c.cases.length>MAX_FIRMWARE_CASES)throw Error(`Firmware suite requires version 1 and 1..${MAX_FIRMWARE_CASES} cases`);
        const board=literal(c.board,'board',128),device=literal(c.device,'device',128),serial=literal(c.serial,'serial',128),engine=c.engine??'renode';
        if(!['renode','qemu'].includes(engine))throw Error('Choose renode or qemu for the suite');
        const ids=new Set<string>(),paths=new Set<string>();
        for(const row of c.cases){
            if(!row||typeof row!=='object'||Array.isArray(row))throw Error('Supply suite case objects');
            for(const key of Object.keys(row))if(!['id','peripheral','scope','config_path'].includes(key))throw Error('Unknown suite case field: '+key);
            if(typeof row.id!=='string'||!/^[a-z0-9][a-z0-9_-]{0,63}$/.test(row.id)||ids.has(row.id))throw Error('Suite case IDs must be unique bounded catalog IDs');
            ids.add(row.id);literal(row.peripheral,'peripheral',128);literal(row.scope,'scope',2048);
            const file=await this.deps.resolve(literal(row.config_path,'case config_path',2048));
            if(paths.has(file.toLowerCase()))throw Error('Suite cases must use distinct recipes');paths.add(file.toLowerCase());
        }
        const chosen=selected===undefined?[...ids]:selected;
        if(!Array.isArray(chosen)||!chosen.length||chosen.length>MAX_FIRMWARE_CASES||new Set(chosen).size!==chosen.length||chosen.some(id=>!ids.has(id)))throw Error('Choose unique existing suite case IDs');
        const gaps=c.gaps??[];
        if(!Array.isArray(gaps)||gaps.length>32)throw Error('Supply up to 32 suite gaps');
        for(const gap of gaps){
            if(!gap||typeof gap!=='object'||Array.isArray(gap)||Object.keys(gap).some(k=>!['peripheral','kind','detail'].includes(k)))throw Error('Invalid suite gap');
            literal(gap.peripheral,'gap peripheral',128);literal(gap.kind,'gap kind',128);literal(gap.detail,'gap detail',2048);
        }
        const cases:Args[]=[];let target:string|undefined;
        for(const row of c.cases.filter((r:Args)=>chosen.includes(r.id))){
            const plan=await this.plan(row.config_path);
            if(plan.target.device!==device||plan.target.serial!==serial||plan.simulation?.board!==board||plan.simulation?.engine!==engine)throw Error('Suite target/board/engine mismatch in '+row.id);
            const identity=JSON.stringify({target:plan.target,revision:plan.simulation?.revision??null,execution:plan.simulation?.execution??null});
            if(target&&target!==identity)throw Error('All suite cases must use the same exact target, tool, interface, simulation revision and execution settings');target=identity;
            cases.push({...row,plan});
        }
        const base={config_path:configPath,board,device,serial,engine,target:cases[0].plan.target,simulation_revision:cases[0].plan.simulation?.revision,simulation_execution:cases[0].plan.simulation?.execution,cases,gaps};
        const resume=resumeReport===undefined?undefined:await this.resumePlan(base,resumeReport),plan={...base,...(resume?{resume}:{})};
        return {...plan,plan_id:hash(text+'\n'+JSON.stringify(plan))};
    }
    private async evidenceFile(input:unknown,limit:number){
        const file=await this.deps.resolve(literal(input,'evidence path',2048)),stat=await fs.stat(file);
        if(!stat.isFile()||stat.size>limit)throw Error('Evidence file exceeds its size limit');
        const bytes=await fs.readFile(file);if(bytes.length>limit)throw Error('Evidence file exceeds its size limit');
        return {path:file,sha256:hash(bytes),bytes,limit};
    }
    private async evidenceJSON(input:unknown){
        const file=await this.evidenceFile(input,4*1024*1024),value=JSON.parse(file.bytes.toString('utf8'));
        if(!value||typeof value!=='object'||Array.isArray(value))throw Error('Supply a saved evidence object');
        return {...file,value};
    }
    private async resumePlan(plan:Args,input:unknown){
        const source=await this.evidenceJSON(input),old=source.value;
        if(!old.plan||!Array.isArray(old.results)||old.results.length>MAX_FIRMWARE_CASES||!Array.isArray(old.plan.cases)||old.plan.cases.length>MAX_FIRMWARE_CASES)throw Error('Supply a saved suite report');
        if(await this.deps.resolve(old.plan.config_path)!==plan.config_path||['board','device','serial','engine'].some(k=>old.plan[k]!==plan[k])||
           ['device','tool','serial','interface'].some(k=>old.plan.target?.[k]!==plan.target[k]))throw Error('Resume report belongs to a different suite or exact target');
        let ownerStopped:undefined|boolean;
        if(old.status==='running'){
            const pid=integer(old.owner_pid,1,2147483647,-1);let exists=true;
            try{process.kill(pid,0);}catch(e){if((e as NodeJS.ErrnoException).code==='ESRCH')exists=false;}
            if(exists)throw Error('The saved suite owner still exists or cannot be checked; do not resume a live run');
            ownerStopped=true;
        }else if(!['passed','failed','coverage_gap','cancelled','incomplete'].includes(old.status))throw Error('Unsupported saved suite status');
        const ids=old.results.map((r:Args)=>r.id);if(new Set(ids).size!==ids.length)throw Error('Duplicate saved case results');
        const candidates:Args[]=[];
        for(const row of plan.cases){
            const result=old.results.find((r:Args)=>r.id===row.id),prior=old.plan.cases.find((r:Args)=>r.id===row.id);
            if(!result||!['passed','reused'].includes(result.status)||prior?.plan?.plan_id!==row.plan.plan_id||prior.scope!==row.scope||prior.peripheral!==row.peripheral)continue;
            const inputs:Args[]=[];
            const read=async(path:unknown,json=true)=>{
                const f=json?await this.evidenceJSON(path):await this.evidenceFile(path,64*1024*1024);
                inputs.push({path:f.path,sha256:f.sha256,limit:f.limit});return f;
            };
            let file=await read(result.report_path) as Awaited<ReturnType<FirmwareWorkflow['evidenceJSON']>>,child=file.value;
            if(child.plan?.plan_id!==row.plan.plan_id||child.status!==result.status||child.firmware_sha256!==result.firmware_sha256)throw Error('Saved case result does not match its report');
            let artifact=await read(child.programmed_file,false);
            if(artifact.sha256!==child.firmware_sha256)throw Error('Saved ELF snapshot changed');
            if(child.status==='reused'){
                const reference=child.reused_from;file=await read(reference?.report_path) as typeof file;
                if(file.sha256!==reference.report_sha256)throw Error('Retained source report changed');
                child=file.value;artifact=await read(child.programmed_file,false);
                if(artifact.sha256!==result.firmware_sha256)throw Error('Retained source ELF changed');
            }
            if(child.status!=='passed'||child.hardware_status!=='passed'||child.simulation?.status!=='passed'||child.comparison?.same_elf!==true||
               child.plan?.plan_id!==row.plan.plan_id||child.firmware_sha256!==artifact.sha256||child.recovery_state?.state!=='idle'||child.debugger_disconnected!==true||
               child.simulation?.firmware_sha256!==artifact.sha256||child.simulation?.runner?.exit_code!==0||child.simulation?.runner?.status!=='exit'||child.simulation?.coverage?.gaps?.length)throw Error('Saved case is not a clean passing pair');
            validateAcquisitionEvidence(row.plan,child);
            for(const serial of [child.serial,child.simulation.serial]){
                if(!serial||typeof serial.raw_base64!=='string'||typeof serial.raw_sha256!=='string')throw Error('Saved pair is missing raw transcript evidence');
                const raw=Buffer.from(serial.raw_base64,'base64'),normalized=raw.toString('utf8').replace(/\r\n?/g,'\n');
                if(raw.toString('base64')!==serial.raw_base64||hash(raw)!==serial.raw_sha256||normalized!==(serial.startup_text??'')+serial.text||!checkTranscript(row.plan.serial,serial).passed)throw Error('Saved transcript evidence changed or does not pass current checks');
            }
            if(row.plan.comparison?.uart==='normalized-bytes'&&compareUart(child).equal!==true)throw Error('Saved strict UART comparison does not agree');
            if(row.plan.simulation?.execution){
                const receipt=child.simulation.runner.execution,expected=row.plan.simulation.execution;
                if(receipt?.verified!==true||JSON.stringify(receipt.before)!==JSON.stringify(expected)||JSON.stringify(receipt.after)!==JSON.stringify(expected))throw Error('Saved execution settings were not attested');
            }
            candidates.push({id:row.id,plan_id:row.plan.plan_id,firmware_sha256:artifact.sha256,report_path:file.path,report_sha256:file.sha256,
                original_finished_at:child.finished_at,inputs});
        }
        return {source_report:source.path,source_sha256:source.sha256,source_status:old.status,owner_confirmed_stopped:ownerStopped,candidates,
            note:'Every case is rebuilt once. Only an identical ELF and unchanged plan can reuse prior passing evidence; reused cases have no fresh simulator/hardware run.'};
    }
    private async checkResume(resume:Args,all=false){
        const files=[{path:resume.source_report,sha256:resume.source_sha256,limit:4*1024*1024},...(all?resume.candidates.flatMap((c:Args)=>c.inputs):[])];
        for(const expected of files){const actual=await this.evidenceFile(expected.path,expected.limit);if(actual.sha256!==expected.sha256)throw Error('Resume evidence changed; re-plan before continuing');}
    }
    async verifySuite(input:string|undefined,planId:unknown,selected?:unknown,resumeReport?:unknown){
        if(this.running)throw Error('Firmware verification is already running');
        const controller=new AbortController();this.suiteController=controller;
        const report:Args={run_id:randomUUID(),owner_pid:process.pid,started_at:new Date().toISOString(),status:'running',completed:false,results:[]};
        let reportPath:string|undefined;
        const persist=async()=>{if(reportPath){await fs.writeFile(reportPath+'.tmp',JSON.stringify(report,null,2));await fs.rename(reportPath+'.tmp',reportPath);}};
        try{
            const plan=await this.suitePlan(input,selected,resumeReport);controller.signal.throwIfAborted();
            if(plan.plan_id!==planId)throw Error('Firmware suite, recipe, task or runtime changed. Run firmware_suite_plan again before approval.');
            if(this.deps.dirty())throw Error('Save project edits explicitly before firmware verification');
            report.plan=plan;report.gaps=plan.gaps;
            const runDir=await this.deps.resolve(path.join(path.dirname(plan.config_path),'runs',report.run_id));
            await fs.mkdir(runDir,{recursive:true});reportPath=await this.deps.resolve(path.join(runDir,'suite-report.json'));await persist();
            for(const row of plan.cases){
                if(plan.resume)await this.checkResume(plan.resume);
                controller.signal.throwIfAborted();report.current=row.id;await persist();
                const candidate=plan.resume?.candidates.find((c:Args)=>c.id===row.id);
                const result:Args=await this.verifyRun(row.config_path,row.plan.plan_id,controller,candidate);
                report.results.push({id:row.id,peripheral:row.peripheral,scope:row.scope,status:result.status,hardware_status:result.hardware_status,
                    simulation_status:result.status==='reused'?'retained':result.simulation?.status,firmware_sha256:result.firmware_sha256,same_elf:result.comparison?.same_elf,
                    coverage_gaps:result.comparison?.coverage_gaps??[],report_path:result.report_path,error:result.error,reused_from:result.reused_from,fresh_hardware_run:result.status==='reused'?false:undefined});
                await persist();
                if(controller.signal.aborted)throw Error('Firmware suite cancelled');
                // A completed failing check is evidence; a transport/build/cleanup failure stops the matrix.
                if(!['passed','failed','diverged','coverage_gap','reused'].includes(result.status))throw Error('Suite stopped after incomplete case '+row.id);
                if(result.status!=='reused'&&(result.cleanup_error||result.recovery_status_error||result.recovery_state?.state!=='idle'))throw Error('Probe idle state was not confirmed; suite stopped');
            }
            if(plan.resume)await this.checkResume(plan.resume,true);
            report.completed=true;
            report.status=report.results.some((r:Args)=>['failed','diverged'].includes(r.status))?'failed':
                plan.gaps.length||report.results.some((r:Args)=>r.status==='coverage_gap')?'coverage_gap':'passed';
        }catch(e){report.status=controller.signal.aborted?'cancelled':'incomplete';report.error=String((e as Error).message);}
        finally{
            report.finished_at=new Date().toISOString();
            report.counts=Object.fromEntries(['passed','failed','diverged','coverage_gap','incomplete','cancelled','reused'].map(s=>[s,report.results.filter((r:Args)=>r.status===s).length]));
            report.uniform_fresh_run=report.counts.reused===0;
            try{await persist();}catch(e){report.status='incomplete';report.report_error=String(e);}
            this.suiteController=undefined;
        }
        return {...report,plan:report.plan?{config_path:report.plan.config_path,plan_id:report.plan.plan_id,target:report.plan.target,board:report.plan.board,engine:report.plan.engine,simulation_revision:report.plan.simulation_revision,simulation_execution:report.plan.simulation_execution,resume:report.plan.resume}:undefined,report_path:reportPath};
    }
    async plan(input='.pp/firmware-test.json'){
        const configPath=await this.deps.resolve(input),stat=await fs.stat(configPath);
        if(stat.size>32768)throw Error('Firmware test recipe exceeds 32 KiB');
        const text=await fs.readFile(configPath,'utf8');return this.recipePlan(JSON.parse(text),configPath,text);
    }
    async recipePlan(c:Args,configPath:string,text=JSON.stringify(c,null,2)+'\n'){
        configPath=await this.deps.resolve(configPath);
        if(c.version!==1)throw Error('Firmware test recipe requires version: 1');
        for(const key of Object.keys(c))if(!['version','build_task','build_task_id','program','target','serial','simulation','comparison','debug_expressions','build_timeout_ms','acquisition','qualification_freeze'].includes(key))throw Error('Unknown firmware recipe field: '+key);
        for(const key of Object.keys(c.target??{}))if(!['device','tool','serial','interface'].includes(key))throw Error('Unknown target field: '+key);
        for(const key of Object.keys(c.serial??{}))if(!['usb_serial','baud','timeout_ms','completion_line','start_line','expected_lines','forbidden_lines','max_bytes'].includes(key))throw Error('Unknown serial field: '+key);
        const buildTask=literal(c.build_task,'build_task'),program=await this.deps.resolve(literal(c.program,'program',2048));
        const target:Args={};for(const field of ['device','tool','serial','interface'])target[field]=literal(c.target?.[field],field,128);
        if(!['UPDI','SWD','ICSP','JTAG','PDI','4-Wire JTAG','2-wire JTAG'].includes(target.interface))throw Error('Choose a supported hardware interface');
        const serial:SerialConfig={usb_serial:literal(c.serial?.usb_serial??target.serial,'USB serial',128),baud:integer(c.serial?.baud,1200,4000000,115200),
            timeout_ms:integer(c.serial?.timeout_ms,100,60000,15000),completion_line:literal(c.serial?.completion_line,'completion_line'),
            ...(c.serial?.start_line===undefined?{}:{start_line:literal(c.serial.start_line,'start_line',512)}),
            ...(c.serial?.max_bytes===undefined?{}:{max_bytes:serialByteLimit(c.serial)}),
            expected_lines:lines(c.serial?.expected_lines,'expected_lines',true),forbidden_lines:lines(c.serial?.forbidden_lines,'forbidden_lines')};
        if([...serial.expected_lines,...serial.forbidden_lines].join('\n').length>8192)throw Error('Serial expectations exceed 8192 characters');
        const expressions=c.debug_expressions??[];
        if(!Array.isArray(expressions)||expressions.length>8||expressions.some(e=>typeof e!=='string'||!e.trim()||e.length>1024||/[\r\n;`]/.test(e)))throw Error('Supply up to eight debugger expressions');
        const taskId=c.build_task_id===undefined?undefined:literal(c.build_task_id,'build_task_id',128);
        const timeout=integer(c.build_timeout_ms,1000,600000,120000),task=await this.deps.task(buildTask,taskId);
        let simulation:Args|undefined;
        if(c.simulation!==undefined){
            if(!c.simulation||typeof c.simulation!=='object'||Array.isArray(c.simulation))throw Error('Supply a simulation object');
            for(const key of Object.keys(c.simulation))if(!['board','engine','timeout_ms','required_features','revision','execution','nvm_timing_profile'].includes(key))throw Error('Unknown simulation field: '+key);
            const board=literal(c.simulation.board,'simulation board',128),engine=c.simulation.engine??'renode';
            if(!/^[a-z0-9][a-z0-9_-]*$/.test(board))throw Error('Use a simulation board catalog ID');
            if(!['renode','qemu'].includes(engine))throw Error('Choose renode or qemu for simulation');
            const revision=c.simulation.revision===undefined?undefined:integer(c.simulation.revision,0,15,-1);
            if(revision!==undefined&&engine!=='renode')throw Error('An explicit simulation revision requires Renode');
            const nvmProfile=c.simulation.nvm_timing_profile;
            if(nvmProfile!==undefined){
                if(typeof nvmProfile!=='string'||!['observed-nominal','published-max'].includes(nvmProfile))throw Error('Choose observed-nominal or published-max NVM timing profile');
                if(engine!=='renode'||target.device.toLowerCase()!=='pic32cm5164jh01048'||revision!==2)throw Error('NVM timing profiles require exact PIC32CM5164JH01048 revision 2 on Renode');
            }
            let execution:Args|undefined;
            if(c.simulation.execution!==undefined){
                if(engine!=='renode')throw Error('Explicit CPU execution settings require Renode');
                const e=c.simulation.execution;
                if(!e||typeof e!=='object'||Array.isArray(e)||Object.keys(e).length!==2||Object.keys(e).some(k=>!['mips','max_block_size'].includes(k)))throw Error('Execution requires exactly mips and max_block_size');
                execution={mips:integer(e.mips,1,10000,-1),max_block_size:integer(e.max_block_size,1,2047,-1)};
            }
            const required=lines(c.simulation.required_features,'required_features');
            if(required.length>16||required.some(f=>!/^[a-z0-9][a-z0-9_-]{0,127}$/.test(f)))throw Error('Supply up to sixteen catalog feature IDs');
            simulation=await (this.deps.simulationPlan??planSimulation)({board,engine,device:target.device,required_features:required,...(revision===undefined?{}:{revision}),...(execution?{execution}:{}),...(nvmProfile===undefined?{}:{nvm_timing_profile:nvmProfile}),
                timeout_ms:integer(c.simulation.timeout_ms,100,60000,serial.timeout_ms)});
        }
        let comparison:Args|undefined;
        if(c.comparison!==undefined){
            const v=c.comparison;
            if(!simulation||!v||typeof v!=='object'||Array.isArray(v)||Object.keys(v).length!==1||v.uart!=='normalized-bytes')throw Error('Comparison requires simulation and exactly uart: normalized-bytes');
            comparison={uart:'normalized-bytes'};
        }
        const acquisition=acquisitionPlan(c.acquisition,simulation?.engine,expressions);
        const freeze=await qualificationFreeze(c.qualification_freeze,p=>this.deps.resolve(p),program,target,simulation);
        const plan={config_path:configPath,build_task:buildTask,...(taskId?{build_task_id:taskId}:{}),program,target,serial,...(simulation?{simulation}:{}),...(comparison?{comparison}:{}),...(acquisition?{acquisition}:{}),...(freeze?{qualification_freeze:freeze}:{}),debug_expressions:expressions,build_timeout_ms:timeout,task};
        return {...plan,plan_id:hash(text+'\n'+JSON.stringify(plan))};
    }
    async verify(input:string|undefined,planId:unknown){
        if(this.running)throw Error('Firmware verification is already running');
        return this.verifyRun(input,planId,new AbortController());
    }
    private async verifyRun(input:string|undefined,planId:unknown,controller:AbortController,reuse?:Args){
        this.controller=controller;const signal=controller.signal;
        let capture:CaptureHandle|undefined,sessionId:string|undefined,reportPath:string|undefined,released=false;
        let previousArtifact:{original:string;backup:string}|undefined,produced=false;
        const report:Args={run_id:randomUUID(),started_at:new Date().toISOString(),status:'running',phase:'preflight',phases:[]};
        const persist=async()=>{if(reportPath){await fs.writeFile(reportPath+'.tmp',JSON.stringify(report,null,2));await fs.rename(reportPath+'.tmp',reportPath);}};
        const phase=async(name:string)=>{report.phase=name;report.phases.push({phase:name,at:new Date().toISOString()});await persist();};
        try{
            const plan=await this.plan(input);signal.throwIfAborted();
            if(plan.plan_id!==planId)throw Error('Firmware recipe or build task changed. Run firmware_plan again before approval.');
            report.plan=plan;
            if(this.deps.dirty())throw Error('Save project edits explicitly before firmware verification');
            if(this.deps.busy?.()){
                await this.deps.waitForIdle?.(signal);signal.throwIfAborted();
                if(this.deps.busy?.())throw Error('A project task is already running. Wait for it before firmware verification.');
                if(this.deps.dirty())throw Error('Project edits became unsaved while waiting for a task');
                if((await this.plan(input)).plan_id!==planId)throw Error('Firmware recipe or task changed while waiting. Run firmware_plan again.');
            }
            const status=await this.deps.debug('status',{});
            if(status.active_session)throw Error('A debug session is active. End it before firmware verification.');
            const runDir=await this.deps.resolve(path.join(path.dirname(plan.config_path),'runs',report.run_id));
            await fs.mkdir(runDir,{recursive:true});reportPath=await this.deps.resolve(path.join(runDir,'report.json'));
            await phase('build');
            try{
                const prior=await fs.stat(plan.program);
                if(!prior.isFile()||prior.size>64*1024*1024)throw Error('Existing ELF must be a file under 64 MiB');
                const backup=await this.deps.resolve(path.join(runDir,'previous.elf'));
                // Removing only the output forces ordinary incremental builders
                // to relink, while retaining their compiled objects and old ELF.
                await fs.rename(plan.program,backup);previousArtifact={original:plan.program,backup};
                report.previous_artifact=backup;await persist();
            }catch(e){if((e as NodeJS.ErrnoException).code!=='ENOENT')throw e;}
            report.build=await this.deps.build(plan.build_task,signal,plan.build_timeout_ms,plan.build_task_id);signal.throwIfAborted();
            if(report.build.exit_code!==0||report.build.running||report.build.cancellation_requested)throw Error('Build did not finish with an observed zero process exit code');
            await phase('artifact');let artifact;
            try{artifact=await fs.stat(plan.program,{bigint:true});}catch(e){if((e as NodeJS.ErrnoException).code==='ENOENT')throw Error('Build did not produce a fresh ELF');throw e;}
            if(!artifact.isFile()||artifact.size>64n*1024n*1024n||artifact.size<20n)throw Error('Build did not produce an ELF under 64 MiB');
            produced=true;
            const bytes=await fs.readFile(plan.program);report.firmware_sha256=hash(bytes);
            const programmed=await this.deps.resolve(path.join(runDir,'firmware.elf'));await fs.writeFile(programmed,bytes,{flag:'wx'});
            report.programmed_file=programmed;
            const validateFreeze=async()=>{
                if(!plan.qualification_freeze)return;
                const checked=await qualificationFreeze('.pp/qualification-freeze.json',p=>this.deps.resolve(p),plan.program,plan.target,plan.simulation);
                if(JSON.stringify(checked)!==JSON.stringify(plan.qualification_freeze)||report.firmware_sha256!==checked!.firmware_sha256)throw Error('Qualification freeze changed during the build; no programming started');
                report.qualification_freeze={...checked,validated_at:new Date().toISOString()};await persist();
            };
            await validateFreeze();
            if(reuse&&reuse.plan_id===plan.plan_id&&reuse.firmware_sha256===report.firmware_sha256){
                for(const expected of reuse.inputs){const current=await this.evidenceFile(expected.path,expected.limit);if(current.sha256!==expected.sha256)throw Error('Retained evidence changed during rebuild');}
                report.status='reused';report.phase='retained';report.report_path=reportPath;report.fresh_hardware_run=false;
                report.reused_from={report_path:reuse.report_path,report_sha256:reuse.report_sha256,firmware_sha256:reuse.firmware_sha256,original_finished_at:reuse.original_finished_at};
                report.comparison={status:'retained',same_elf:true,note:'Current rebuilt ELF and approval plan match a retained passing pair. No fresh simulator or hardware execution.'};
                return report;
            }
            const stimulus=plan.acquisition?challenge():undefined;
            if(stimulus)report.acquisition={policy:plan.acquisition,nonce:stimulus.nonce,stimulus:stimulus.stimulus,target_execution:'not_verified'};
            if(plan.simulation){
                signal.throwIfAborted();await phase('simulation');
                try{
                    report.simulation=await (this.deps.simulate??simulationRequest)({action:'run',simulation:plan.simulation,elf:programmed,
                        firmware_sha256:report.firmware_sha256,serial:plan.serial,...(stimulus?{uart_stimulus:{base64:stimulus.payload.toString('base64'),delay_ms:plan.acquisition!.simulation_delay_ms}}:{})},signal);
                    const simulated=report.simulation.serial;
                    if(simulated){
                        simulated.checks=checkTranscript(plan.serial,simulated);
                        if(stimulus){simulated.checks.challenge=checkChallenge({...simulated,uart_stimulus:report.simulation.runner?.uart_stimulus},stimulus.nonce,plan.acquisition!.echo_prefix,false);simulated.checks.passed&&=simulated.checks.challenge.passed;}
                        report.simulation.status=['complete','firmware_exit'].includes(simulated.reason)?(simulated.checks.passed?'passed':'failed'):'incomplete';
                    }
                    if(report.simulation.runner?.status==='timeout'){report.simulation.status='incomplete';report.simulation.error='Simulator did not finish before its deadline. The simulator runner currently requires a terminal PP:EXIT line.';}
                    else if(report.simulation.status==='passed'&&report.simulation.runner?.exit_code!==0){report.simulation.status='incomplete';report.simulation.error='Simulator runner reported a nonzero exit despite completed transcript checks';}
                    if(simulated&&report.simulation.firmware_sha256!==report.firmware_sha256){report.simulation.status='incomplete';report.simulation.error='Simulator did not attest the same ELF snapshot';}
                }catch(e){signal.throwIfAborted();report.simulation={status:'incomplete',coverage:plan.simulation.coverage,runtime:plan.simulation.runtime,error:String((e as Error).message)};
                    if((e as Args).cleanup_unconfirmed)throw e;}
            }
            if(hash(await fs.readFile(programmed))!==report.firmware_sha256)throw Error('The ELF snapshot changed before programming');
            await validateFreeze();
            signal.throwIfAborted();await phase('program');
            const launched=await this.deps.debug('start_hardware',{program:programmed,...plan.target,stop_on_entry:true});
            const selected=launched.sessions?.find((s:Args)=>s.target==='physical'&&s.session_id===launched.active_session);
            sessionId=selected?.session_id;
            report.hardware_host=launched.hardware_host;report.session_id=sessionId;
            if(!launched.started||!sessionId)throw Error('Hardware launch did not establish the requested session');
            signal.throwIfAborted();const entry=await this.deps.debug('wait',{session_id:sessionId,timeout_ms:30000});
            if(!entry.current_stop)throw Error('Hardware never reported an entry halt; serial execution was not started');
            await phase('serial');capture=(this.deps.capture??startSerialCapture)(plan.serial,signal);
            const identity=await capture.ready;signal.throwIfAborted();
            report.serial_identity=identity;await persist();
            if(stimulus){
                await this.deps.debug('resume',{...entry.current_stop,wait_for_stop_ms:0});report.acquisition.resumed_at=new Date().toISOString();
                await delay(plan.acquisition!.delay_ms,signal);
                if(plan.acquisition!.debugger==='released'){
                    await phase('release');report.acquisition.release_requested_at=new Date().toISOString();await persist();
                    const detached=await this.deps.debug('control',{session_id:sessionId,action:'detach'});
                    report.acquisition.detach_result=detached;
                    if(detached.requested!=='detach'||detached.target_execution!=='not_verified')throw Error('Detach did not attest the requested non-terminating release');
                    releasedState(detached,report.hardware_host?.generation);
                    report.acquisition.release_status=await this.deps.debug('status',{});
                    releasedState(report.acquisition.release_status,report.hardware_host?.generation);
                    released=true;report.debugger_disconnected=true;report.acquisition.release_confirmed_at=new Date().toISOString();await persist();
                }
                signal.throwIfAborted();report.acquisition.capture_started_at=new Date().toISOString();capture.start(stimulus.payload);
            }else {capture.start();await this.deps.debug('resume',{...entry.current_stop,wait_for_stop_ms:0});}
            const serial=await capture.result;report.serial={...serial,...identity,checks:checkTranscript(plan.serial,serial)};
            if(stimulus){
                const proof=checkChallenge(serial,stimulus.nonce,plan.acquisition!.echo_prefix,true);
                report.serial.checks.challenge=proof;report.serial.checks.passed&&=proof.passed;
                report.acquisition.completed_at=new Date().toISOString();
                if(proof.passed)report.acquisition.target_execution='verified_by_fresh_uart_challenge';
                if(report.serial.checks.passed&&(!plan.simulation||report.simulation?.status==='passed'))validateAcquisitionEvidence(plan,report);
            }
            if(plan.debug_expressions.length){
                await phase('inspect');signal.throwIfAborted();
                const state=await this.deps.debug('status',{});
                if(!state.current_stop||state.current_stop.session_id!==sessionId)await this.deps.debug('control',{session_id:sessionId,action:'pause'});
                const stopped=await this.deps.debug('wait',{session_id:sessionId,timeout_ms:10000});
                if(!stopped.current_stop)throw Error('Hardware did not stop for the requested debug evidence');
                report.debug_snapshot={...await this.deps.debug('snapshot',{...stopped.current_stop,expressions:plan.debug_expressions}),target:'physical'};
                if(report.debug_snapshot.expressions.some((e:Args)=>e.error))throw Error('A requested debugger expression could not be inspected');
            }
            signal.throwIfAborted();
            if(hash(await fs.readFile(programmed))!==report.firmware_sha256)throw Error('The programmed ELF snapshot changed during verification');
            const completed=['complete','firmware_exit'].includes(serial.reason);
            report.status=completed?(report.serial.checks.passed?'passed':'failed'):'incomplete';report.phase=completed?'complete':'serial';
            if(!completed)report.error='Physical serial capture did not finish a complete test run: '+serial.reason;
        }catch(e){report.status=signal.aborted?'cancelled':'incomplete';report.error=String((e as Error).message);}
        finally{
            if(previousArtifact&&!produced){
                try{await fs.copyFile(previousArtifact.backup,previousArtifact.original,constants.COPYFILE_EXCL);report.previous_artifact_restored=true;}
                catch(e){if((e as NodeJS.ErrnoException).code!=='EEXIST'){report.artifact_restore_error=String(e);report.status='incomplete';}}
            }
            try{if(capture)await capture.stop();}catch(e){report.serial_cleanup_error=String(e);report.status='incomplete';}
            if(sessionId){
                try{if(!released)await this.deps.debug('control',{session_id:sessionId,action:'stop'});report.debugger_disconnected=true;}
                catch(e){report.cleanup_error=String((e as Error).message);report.status='incomplete';}
                try{
                    const state=await this.deps.debug('status',{});report.recovery_state=state.hardware_host;
                    if(state.active_session===sessionId||(state.hardware_host&&state.hardware_host.state!=='idle')){report.cleanup_error='Hardware worker did not return to idle after disconnect';report.status='incomplete';}
                }catch(e){report.recovery_status_error=String(e);report.status='incomplete';}
            }
            report.finished_at=new Date().toISOString();
            if(report.status==='reused')report.hardware_status='retained';
            else if(report.plan?.simulation){
                report.hardware_status=report.status;
                report.comparison=compareRuns(report);
                if(['passed','failed'].includes(report.status))report.status=report.comparison.status;
            }
            if(reportPath){
                try{await persist();}
                catch(e){report.report_error=String(e);report.status='incomplete';}
            }
            this.controller=undefined;
        }
        const serialReply=report.serial?{...report.serial,text:report.serial.text.slice(-8192),startup_text:report.serial.startup_text?.slice(-2048),transcript_truncated:report.serial.text.length>8192}:undefined;
        if(serialReply)delete serialReply.raw_base64;
        const simulationReply=report.simulation?{...report.simulation}:undefined;
        if(simulationReply?.serial){simulationReply.serial={...simulationReply.serial,text:simulationReply.serial.text.slice(-8192),startup_text:simulationReply.serial.startup_text?.slice(-2048),transcript_truncated:simulationReply.serial.text.length>8192};delete simulationReply.serial.raw_base64;}
        return {...report,plan:report.plan?{config_path:report.plan.config_path,plan_id:report.plan.plan_id,build_task:report.plan.build_task,program:report.plan.program,target:report.plan.target}:undefined,
            report_path:reportPath,serial:serialReply,simulation:simulationReply};
    }
}

function compareUart(report:Args):Args{
    try{
        const normalized=(serial:Args)=>{
            if(typeof serial?.raw_base64!=='string'||typeof serial.raw_sha256!=='string')throw Error('Raw UART evidence is missing');
            const raw=Buffer.from(serial.raw_base64,'base64');
            if(raw.toString('base64')!==serial.raw_base64||hash(raw)!==serial.raw_sha256||raw.length!==serial.bytes||raw.length>serialByteLimit(report.plan.serial))throw Error('Raw UART evidence failed integrity or bound checks');
            // Latin1 preserves every byte, including invalid UTF-8. Normalize
            // CRLF and standalone CR only; no whitespace/data filtering.
            return Buffer.from(raw.toString('latin1').replace(/\r\n?/g,'\n'),'latin1');
        };
        const simulated=normalized(report.simulation.serial),physical=normalized(report.serial),equal=simulated.equals(physical);
        let firstDifference=0;while(firstDifference<Math.min(simulated.length,physical.length)&&simulated[firstDifference]===physical[firstDifference])firstDifference++;
        return {policy:'normalized-bytes',available:true,equal,first_difference:equal?null:firstDifference,
            simulation:{bytes:simulated.length,sha256:hash(simulated)},hardware:{bytes:physical.length,sha256:hash(physical)}};
    }catch(e){return {policy:'normalized-bytes',available:false,equal:null,error:String(e)};}
}
function compareRuns(report:Args){
    const sim=report.simulation,hardware=report.serial,config=report.plan.serial;
    const rows:Args[]=[];
    if(sim?.serial?.checks&&hardware?.checks){
        const s=sim.serial.checks,h=hardware.checks;
        rows.push({check:'completion_line',line:config.completion_line,simulation:s.completed,hardware:h.completed});
        for(const line of config.expected_lines)rows.push({check:'expected_line',line,simulation:!s.missing_lines.includes(line),hardware:!h.missing_lines.includes(line)});
        for(const line of config.forbidden_lines)rows.push({check:'forbidden_line_absent',line,simulation:!s.forbidden_lines.includes(line),hardware:!h.forbidden_lines.includes(line)});
        rows.push({check:'firmware_exit_zero_if_present',simulation:s.firmware_exit_code===undefined||s.firmware_exit_code===0,hardware:h.firmware_exit_code===undefined||h.firmware_exit_code===0});
        if(report.plan.acquisition)for(const check of ['echoed','transmitted'])rows.push({check:'uart_challenge_'+check,simulation:s.challenge?.[check]===true,hardware:h.challenge?.[check]===true});
    }
    const completed=['passed','failed'].includes(sim?.status)&&['passed','failed'].includes(report.hardware_status);
    const gaps=sim?.coverage?.gaps??[],declaredDifferent=rows.some(r=>r.simulation!==r.hardware);
    const uart=report.plan.comparison?.uart==='normalized-bytes'?compareUart(report):undefined;
    const different=declaredDifferent||uart?.equal===false;
    let status='incomplete';
    if(['passed','failed'].includes(report.hardware_status)){
        if(sim?.status==='coverage_gap')status=report.hardware_status==='failed'?'failed':'coverage_gap';
        else if(completed)status=uart&&!uart.available?'incomplete':different?'diverged':report.hardware_status==='failed'||sim.status==='failed'?'failed':gaps.length?'coverage_gap':'passed';
    }
    return {status,simulation_status:sim?.status??'not_run',hardware_status:report.hardware_status,
        same_elf:typeof report.firmware_sha256==='string'&&typeof sim?.firmware_sha256==='string'&&sim.firmware_sha256===report.firmware_sha256,checks:rows,declared_checks_agree:completed?!declaredDifferent:null,
        ...(uart?{uart_comparison:uart}:{}),
        uart_bytes_equal:sim?.serial?.raw_sha256&&hardware?.raw_sha256?sim.serial.raw_sha256===hardware.raw_sha256:null,
        coverage_gaps:gaps,note:'Compares declared behavioral checks; analog readings may differ. Agreement covers only this test and does not establish model completeness or electrical equivalence.'};
}
