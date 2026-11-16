/* Own the private hardware process tree through a kernel job, without WMI. */
import * as cp from 'child_process';

export interface JobIdentity {pid:number;birth:string;name:string;}
export interface JobSnapshot {protocol:1;kind:'windows-job';supervisor_pid:number;supervisor_birth?:string;root_pid?:number;processes:JobIdentity[];stopped?:boolean;}
const boundedPid=(v:unknown):v is number=>typeof v==='number'&&Number.isInteger(v)&&v>0&&v<=0xffffffff;
function identities(value:any):JobIdentity[]{
    if(!Array.isArray(value)||value.length>16384)throw Error('Invalid hardware job identity list');
    const seen=new Set<number>();
    for(const row of value){
        if(!row||!boundedPid(row.pid)||seen.has(row.pid)||typeof row.birth!=='string'||!/^\d{17,20}$/.test(row.birth)||typeof row.name!=='string'||!row.name||/[\r\n/\\]/.test(row.name))throw Error('Invalid hardware job process identity');
        seen.add(row.pid);
    }
    return value;
}

export class WindowsHardwareJob {
    readonly child:cp.ChildProcessWithoutNullStreams;
    private input='';private stderr='';private seq=0;private exited=false;
    private ready:Promise<void>;private closed:Promise<void>;
    private resolveReady!:()=>void;private rejectReady!:(e:Error)=>void;
    private resolveClosed!:()=>void;
    private pending=new Map<number,{resolve:(value:any)=>void;reject:(error:Error)=>void;timer:NodeJS.Timeout}>();
    private history=new Map<number,JobIdentity>();private last?:JobSnapshot;private supervisorBirth?:string;
    private stopping?:Promise<void>;private cleanupMethod?:string;private exitVerification?:Record<string,unknown>;
    constructor(private python:string,private script:string,env:NodeJS.ProcessEnv){
        this.ready=new Promise((resolve,reject)=>{this.resolveReady=resolve;this.rejectReady=reject;});void this.ready.catch(()=>{});
        this.closed=new Promise(resolve=>{this.resolveClosed=resolve;});
        this.child=cp.spawn(python,['-X','utf8',script],{env,windowsHide:true,stdio:['pipe','pipe','pipe']});
        this.child.stderr.on('data',data=>{this.stderr=(this.stderr+data.toString()).slice(-8192);});
        this.child.stdin.on('error',error=>this.failed(error));
        this.child.stdout.on('data',data=>{
            this.input+=data.toString();
            if(this.input.length>1024*1024){this.failed(Error('Hardware job control frame exceeded its bound'));this.child.stdin.end();return;}
            let end;
            while((end=this.input.indexOf('\n'))>=0){
                const line=this.input.slice(0,end);this.input=this.input.slice(end+1);
                try{
                    const message=JSON.parse(line);
                    if(message.event==='ready'){
                        if(message.protocol!==1||message.supervisor_pid!==this.child.pid||typeof message.supervisor_birth!=='string'||!/^\d{17,20}$/.test(message.supervisor_birth))throw Error('Hardware supervisor identity/protocol differs');
                        this.supervisorBirth=message.supervisor_birth;
                        this.resolveReady();
                    }else if(Number.isInteger(message.id)){
                        const request=this.pending.get(message.id);
                        if(request){clearTimeout(request.timer);this.pending.delete(message.id);message.error?request.reject(Error(String(message.error))):request.resolve(message.result);}
                    }else throw Error('Invalid hardware job control response');
                }catch(e){this.failed(e instanceof Error?e:Error(String(e)));this.child.stdin.end();}
            }
        });
        this.child.on('error',error=>{this.exited=true;this.failed(error);this.resolveClosed();});
        this.child.on('exit',()=>{this.exited=true;this.failed(Error('Hardware supervisor exited'+(this.stderr?': '+this.stderr:'')));this.resolveClosed();});
    }
    private failed(error:Error){
        this.rejectReady(error);
        for(const request of this.pending.values()){clearTimeout(request.timer);request.reject(error);}this.pending.clear();
    }
    private async request(command:string,args:Record<string,unknown>={},timeout=10000):Promise<any>{
        let readyTimer:NodeJS.Timeout|undefined;
        try{await Promise.race([this.ready,new Promise<never>((_,reject)=>{readyTimer=setTimeout(()=>reject(Error('Hardware job supervisor did not become ready')),timeout);})]);}
        finally{if(readyTimer)clearTimeout(readyTimer);}
        if(this.exited||this.child.stdin.destroyed||this.child.stdin.writableEnded)throw Error('Hardware job supervisor is closed');
        const id=++this.seq;
        return new Promise((resolve,reject)=>{
            const timer=setTimeout(()=>{this.pending.delete(id);reject(Error('Hardware job '+command+' timed out'));},timeout);
            this.pending.set(id,{resolve,reject,timer});this.child.stdin.write(JSON.stringify({id,command,...args})+'\n');
        });
    }
    private accept(value:any):JobSnapshot{
        if(value?.protocol!==1||value.kind!=='windows-job'||value.supervisor_pid!==this.child.pid||value.supervisor_birth!==this.supervisorBirth||value.root_pid!==undefined&&value.root_pid!==null&&!boundedPid(value.root_pid))throw Error('Invalid owned hardware job snapshot');
        for(const row of identities(value.processes))this.history.set(row.pid,{...row});
        this.last=value;return value;
    }
    async launch(argv:string[],cwd?:string):Promise<JobSnapshot>{return this.accept(await this.request('launch',{config:{argv,cwd}}));}
    async inspect():Promise<JobSnapshot>{return this.accept(await this.request('snapshot'));}
    async snapshot(workerPid:number):Promise<JobSnapshot>{
        if(!boundedPid(workerPid))throw Error('Invalid hardware worker PID');
        const result=this.accept(await this.request('snapshot',{required_pid:workerPid}));
        const worker=result.processes.find(p=>p.pid===workerPid);
        if(!worker||!/^Code(?: - Insiders)?\.exe$/i.test(worker.name))throw Error('Could not verify the hardware worker in its private Windows job');
        return result;
    }
    status(includeMembers=false){return {kind:'windows-job',protocol:1,active:!this.exited&&this.last?.stopped!==true,supervisor_pid:this.child.pid,supervisor_birth:this.supervisorBirth,root_pid:this.last?.root_pid,
        observed_processes:this.last?.processes.length??0,stopped:this.last?.stopped===true,cleanup_verified_by:this.cleanupMethod,exit_verification:this.exitVerification,
        ...(includeMembers?{members:(this.last?.processes??[]).map(p=>({...p}))}:{})};}
    stop():Promise<void>{
        if(this.stopping)return this.stopping;
        this.stopping=this.release().catch(error=>{this.stopping=undefined;throw error;});return this.stopping;
    }
    private async waitClosed(){
        let timer:NodeJS.Timeout|undefined;
        try{await Promise.race([this.closed,new Promise<never>((_,reject)=>{timer=setTimeout(()=>reject(Error('Hardware supervisor did not exit; probe remains reserved')),7000);})]);}
        finally{if(timer)clearTimeout(timer);}
    }
    private async verifyExited(){
        // Read only: exact kernel birth/name checks cannot adopt a reused PID.
        const result=await new Promise<string>((resolve,reject)=>{
            const verify=cp.execFile(this.python,['-X','utf8',this.script,'--verify-wait'],{timeout:7000,windowsHide:true,maxBuffer:1024*1024},(error,stdout)=>error?reject(error):resolve(stdout));
            verify.stdin?.end(JSON.stringify([...this.history.values()])+'\n');
        });
        const value=JSON.parse(result);
        this.exitVerification={polls:value.polls,waited_ms:value.waited_ms,first_pending:value.first_pending,errors:value.errors};
        if(value.protocol!==1||identities(value.remaining).length||!Array.isArray(value.errors)||value.errors.length)throw Error('Owned hardware processes remain or cannot be verified after supervisor loss; probe remains reserved: '+JSON.stringify(value));
        this.last={protocol:1,kind:'windows-job',supervisor_pid:this.child.pid!,root_pid:this.last?.root_pid,processes:[],stopped:true};
        this.cleanupMethod='controller-exit-and-exact-kernel-identity-check';
    }
    private async release(){
        if(!this.exited){
            try{
                const result=this.accept(await this.request('stop',{},7000));
                if(result.stopped!==true||result.processes.length)throw Error('Hardware job did not attest empty cleanup');
                this.cleanupMethod='empty-kernel-job';
            }catch(error){
                // EOF closes the controller's non-inheritable job handle. Do
                // not fall back to killing a PID or scanning other profiles.
                this.child.stdin.end();await this.waitClosed();await this.verifyExited();return;
            }
        }else{await this.verifyExited();return;}
        this.child.stdin.end();await this.waitClosed();
    }
}
