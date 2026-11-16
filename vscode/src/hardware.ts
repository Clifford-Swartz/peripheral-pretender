/* Supervise an isolated VS Code host; all Microchip JS/native work stays there. */
import * as cp from 'child_process';
import * as crypto from 'crypto';
import * as fs from 'fs/promises';
import * as net from 'net';
import * as os from 'os';
import * as path from 'path';
import * as vscode from 'vscode';
import {WindowsHardwareJob} from './windows-hardware-job';
import {elfArch} from './debug';
import {mplabBreakpointEnvironment} from './mplab-breakpoint-fix';

type Config=Record<string,any>;
type Phase='idle'|'starting'|'ready'|'connected'|'releasing'|'lost'|'blocked';
export const hardwareType='pp-hardware';
export function hardwareProperties(arch:string|undefined,properties?:Config,symbolLoadStrategy?:string):Config|undefined{
    // Vendor Cortex-M CRC applets can time out before programming begins.
    // Ordinary programming is deterministic; explicit user choices still win.
    const result=arch==='arm'?{'programoptions.smart.program':'Never',...properties}:properties;
    if(symbolLoadStrategy===undefined)return result;
    if(!['On-demand','Preprocess'].includes(symbolLoadStrategy))throw Error('Choose On-demand or Preprocess for symbolLoadStrategy.');
    return {...result,useOnDemandDebugStrategy:String(symbolLoadStrategy==='On-demand')};
}

export class HardwareHost implements vscode.Disposable {
    private phase:Phase='idle';
    private generation=0;
    private serial?:string;
    private error?:string;
    private profile?:string;
    private server?:net.Server;
    private socket?:net.Socket;
    private child?:cp.ChildProcess;
    private job?:WindowsHardwareJob;
    private processGuard?:Config;
    private workerPid?:number;
    private timer?:NodeJS.Timeout;
    private heartbeat=0;
    private token='';
    private sequence=0;
    private pending=new Map<number,{resolve:(v:any)=>void;reject:(e:Error)=>void;timer:NodeJS.Timeout}>();
    private release:Promise<void>=Promise.resolve();
    private session?:vscode.DebugSession;
    private ending=false;
    private startup?:AbortController;
    private identities:Record<string,string>={};
    private backendFix?:Config;
    private diagnostics=false;
    private diagnosticLevel='INFO';
    private disposables:vscode.Disposable[]=[];
    constructor(){
        this.disposables.push(vscode.debug.registerDebugConfigurationProvider(hardwareType,{
            resolveDebugConfigurationWithSubstitutedVariables:async(_folder,config,cancellation)=>{
                if(this.phase==='ready'&&config.ppHardware?.generation===this.generation)return config;
                if(!vscode.workspace.isTrusted)throw Error('Trust the workspace before using hardware debugging.');
                if(vscode.debug.activeDebugSession)throw Error('A debug session is active. End it before launching hardware debugging.');
                for(const key of ['program','device','tool','serial','interface'])if(typeof config[key]!=='string'||!config[key].trim()||/[\r\n]/.test(config[key]))throw Error('Supply a literal '+key+' for hardware debugging.');
                if(config.request!=='launch')throw Error('PP hardware currently supports launch configurations.');
                if(!['updi','swd','icsp','jtag','pdi','4-wire jtag','2-wire jtag'].includes(config.interface.toLowerCase()))throw Error('Choose a supported hardware interface.');
                const stat=await fs.stat(config.program);
                if(!stat.isFile()||stat.size>64*1024*1024||!elfArch(config.program))throw Error('Choose an Arm/AVR ELF under 64 MB.');
                const controller=new AbortController();
                const listener=cancellation?.onCancellationRequested(()=>controller.abort());
                try{
                    if(cancellation?.isCancellationRequested)controller.abort();
                    return await this.prepare({...config,stopOnEntry:config.stopOnEntry!==false,stopAtEntry:config.stopOnEntry!==false},controller.signal) as vscode.DebugConfiguration;
                }finally{listener?.dispose();}
            },
        }));
        this.disposables.push(vscode.debug.registerDebugAdapterDescriptorFactory(hardwareType,{
            createDebugAdapterDescriptor:s=>{
                if(this.phase!=='ready'||s.configuration.ppHardware?.generation!==this.generation)throw Error('Hardware worker is no longer ready. Start a fresh hardware session.');
                this.session=s;this.phase='connected';
                return new vscode.DebugAdapterServer(s.configuration.ppHardware.port,'127.0.0.1');
            },
        }));
        this.disposables.push(vscode.debug.onDidTerminateDebugSession(s=>{
            if(s.id===this.session?.id){if(this.ending)void this.stop();else this.fail('Hardware debug transport ended unexpectedly');}
        }));
        this.disposables.push(vscode.debug.registerDebugAdapterTrackerFactory(hardwareType,{
            createDebugAdapterTracker:s=>({onWillReceiveMessage:m=>{
                if(s.configuration.ppHardware?.generation===this.generation&&m.type==='request'&&['disconnect','terminate'].includes(m.command))this.ending=true;
            },onError:e=>{if(s.configuration.ppHardware?.generation===this.generation&&s.id===this.session?.id)this.fail('Hardware debug transport failed: '+e.message);}}),
        }));
    }
    status(){return {state:this.phase,generation:this.generation,serial:this.serial,worker_pid:this.workerPid,worker_birth:this.workerPid?this.identities[String(this.workerPid)]:undefined,last_error:this.error,backend_fix:this.backendFix,process_guard:this.job?.status(this.diagnostics)??this.processGuard,
        ...(this.diagnostics?{diagnostics:{profile:this.profile,log_level:this.diagnosticLevel}}:{})};}
    private rpc(command:string,config?:Config,timeout=10000):Promise<any>{
        return new Promise((resolve,reject)=>{
            if(!this.socket||this.socket.destroyed){reject(Error('Hardware worker is disconnected'));return;}
            const id=++this.sequence;
            const timer=setTimeout(()=>{this.pending.delete(id);reject(Error(`Hardware worker ${command} timed out`));},timeout);
            this.pending.set(id,{resolve,reject,timer});
            this.socket.write(JSON.stringify({token:this.token,id,command,config})+'\n');
        });
    }
    async prepare(config:Config,signal?:AbortSignal):Promise<Config>{return this.start(config,'prepare',signal);}
    async discover():Promise<Config>{return this.start({},'discover');}
    async definitions(device:string,names:string[]):Promise<Config>{
        if(this.phase==='connected'){
            if(this.session?.configuration.device!==device)throw Error('Choose the active hardware session device for header lookup.');
            return this.rpc('definitions',{device,names},10000);
        }
        return this.start({device,names},'definitions');
    }
    private async start(config:Config,command:'prepare'|'discover'|'definitions',signal?:AbortSignal):Promise<Config>{
        signal?.throwIfAborted();
        if(command==='prepare'&&config.symbolLoadStrategy!==undefined&&!['On-demand','Preprocess'].includes(config.symbolLoadStrategy))throw Error('Choose On-demand or Preprocess for symbolLoadStrategy.');
        await this.release;
        signal?.throwIfAborted();
        if(!['idle','lost'].includes(this.phase))throw Error(this.error||'A hardware probe is already reserved; end its session before launching another.');
        this.phase='starting';this.serial=config.serial;this.error=undefined;this.ending=false;this.identities={};this.backendFix=undefined;this.processGuard=undefined;this.diagnostics=process.env.PP_HARDWARE_BACKEND_TRACE==='1';this.generation++;
        this.diagnosticLevel=['WARNING','FINE'].includes(process.env.PP_HARDWARE_BACKEND_LOG_LEVEL??'')?process.env.PP_HARDWARE_BACKEND_LOG_LEVEL!:'INFO';
        const generation=this.generation;
        const startup=new AbortController();this.startup=startup;
        const cancel=()=>{if(this.startup===startup)void this.stop();};
        signal?.addEventListener('abort',cancel,{once:true});
        const current=()=>{signal?.throwIfAborted();startup.signal.throwIfAborted();if(generation!==this.generation||this.phase!=='starting')throw Error('Hardware launch was cancelled or superseded');};
        this.token=crypto.randomBytes(32).toString('hex');
        try{
            const profile=await fs.mkdtemp(path.join(os.tmpdir(),'pp-hardware-worker-'));
            current();
            this.profile=profile;
            await fs.mkdir(path.join(this.profile,'User'));
            current();
            await fs.writeFile(path.join(this.profile,'User','settings.json'),JSON.stringify({
                'extensions.autoUpdate':false,'extensions.autoCheckUpdates':false,'update.mode':'none',
                'workbench.startupEditor':'none','window.restoreWindows':'none',
                'mplab.coreDebugger.adapterConnection':'port',
                'mplab.platforms.mplabBackend.userDir':path.join(this.profile,'mplab-userdir'),
                'mplab.platforms.mplabBackend.cacheDir':path.join(this.profile,'mplab-cachedir'),
                ...(this.diagnostics?{'mplab.platforms.logLevel':this.diagnosticLevel,'mplab.platforms.mplabBackend.extraArgs':[
                    '-J-Dcom.microchip.mplab.backend.mdbcore.da.DebugAdapterDebugger.level='+this.diagnosticLevel,
                    '-J-Dcom.microchip.mplab.backend.mdbcore.debugger.Debugger.level='+this.diagnosticLevel,
                    '-J-Dcom.microchip.mplab.mdbcore.debugger.MCDebugger.level='+this.diagnosticLevel,
                ]}:{}),
            }));
            current();
            let connected!:(value:void)=>void;
            const hello=new Promise<void>(resolve=>{connected=resolve;});
            this.server=net.createServer(socket=>{
                let input='',authenticated=false;
                socket.on('error',()=>{});
                socket.on('data',data=>{
                    if(generation!==this.generation||authenticated&&this.socket!==socket){socket.destroy();return;}
                    input+=data.toString();
                    if(input.length>1024*1024){socket.destroy();return;}
                    let end;while((end=input.indexOf('\n'))>=0){
                        const line=input.slice(0,end);input=input.slice(end+1);
                        let message:any;try{message=JSON.parse(line);}catch{socket.destroy();return;}
                        if(!authenticated){
                            if(message.event!=='hello'||message.token!==this.token||this.socket||!Number.isInteger(message.pid)||message.pid<=0||message.pid>0xffffffff){socket.destroy();return;}
                            authenticated=true;this.socket=socket;this.workerPid=message.pid;this.heartbeat=Date.now();connected();continue;
                        }
                        if(generation!==this.generation||this.socket!==socket)return;
                        if(message.event==='heartbeat'){
                            this.heartbeat=Date.now();if(message.backend_fix){this.backendFix=message.backend_fix;if(message.backend_fix.status!=='applied')this.lost('MPLAB debugger correction rejected an unreviewed backend class; review the exact backend before retrying.');}
                        }
                        else if(message.event==='failed')this.lost(String(message.error));
                        else if(message.id){const pending=this.pending.get(message.id);if(pending){clearTimeout(pending.timer);this.pending.delete(message.id);message.error?pending.reject(Error(message.error)):pending.resolve(message.result);}}
                    }
                });
                socket.on('close',()=>{if(authenticated&&generation===this.generation&&this.socket===socket&&!['idle','lost','releasing'].includes(this.phase))this.lost('Hardware worker connection closed');});
            });
            await new Promise<void>((resolve,reject)=>{this.server!.once('error',reject);this.server!.listen(0,'127.0.0.1',resolve);});
            current();
            const port=(this.server.address() as net.AddressInfo).port;
            const adapter=vscode.extensions.getExtension('microchip.mplab-core-da');
            if(!adapter)throw Error('Install the official MPLAB Debug Adapter extension.');
            const extensionsDir=path.dirname(adapter.extensionPath);
            const allowed=new Set(['microchip.mplab-core-da','microchip.mplab-extensions-core','microchip.mplab-extensions-platforms']);
            const installed=await fs.readdir(extensionsDir,{withFileTypes:true});
            current();
            const ids=new Set<string>();
            for(const entry of installed){
                if(!entry.isDirectory())continue;
                try{const manifest=JSON.parse(await fs.readFile(path.join(extensionsDir,entry.name,'package.json'),'utf8'));ids.add(manifest.publisher+'.'+manifest.name);}catch{/* Non-extension directory. */}
                current();
            }
            const disabled=[...ids].filter(id=>!allowed.has(id)).flatMap(id=>['--disable-extension',id]);
            const executable=process.platform==='darwin'?path.resolve(vscode.env.appRoot,'../../MacOS/Electron'):process.execPath;
            const env:NodeJS.ProcessEnv=await mplabBreakpointEnvironment(command==='prepare'?config.device:undefined,this.profile!,{...process.env,PP_HW_ENDPOINT:String(port),PP_HW_TOKEN:this.token});
            current();
            // Inherited development/test options must not run PP's acceptance suite in the helper.
            delete env.VSCODE_IPC_HOOK_CLI;delete env.ELECTRON_RUN_AS_NODE;
            const args=['--new-window','--wait','--user-data-dir',this.profile,'--extensions-dir',extensionsDir,
                '--extensionDevelopmentPath='+path.resolve(__dirname,'../hardware-worker'),
                '--disable-workspace-trust','--skip-welcome','--skip-release-notes',...disabled];
            if(process.platform==='win32'){
                const python=path.resolve(__dirname,'../engine/python/python.exe');
                await fs.access(python);current();
                this.job=new WindowsHardwareJob(python,path.resolve(__dirname,'../hardware-worker/windows_job.py'),env);
                this.child=this.job.child;
            }else this.child=cp.spawn(executable,args,{env,windowsHide:true,detached:true,stdio:'ignore'});
            const child=this.child;
            child.on('error',e=>{if(generation===this.generation&&this.child===child)this.lost(String(e));});
            if(this.job){
                child.on('exit',()=>{if(generation===this.generation&&this.child===child)this.lost('Hardware process supervisor exited');});
                await this.job.launch([executable,...args]);current();
            }
            let startupTimer:NodeJS.Timeout|undefined;
            let abortHello:(()=>void)|undefined;
            try{await Promise.race([hello,new Promise<never>((_,reject)=>{startupTimer=setTimeout(()=>reject(Error('Hardware worker startup timed out')),45000);}),
                new Promise<never>((_,reject)=>{abortHello=()=>reject(Error('Hardware launch was cancelled'));startup.signal.addEventListener('abort',abortHello,{once:true});})]);}
            finally{if(startupTimer)clearTimeout(startupTimer);if(abortHello)startup.signal.removeEventListener('abort',abortHello);}
            current();
            this.timer=setInterval(()=>{if(generation===this.generation&&Date.now()-this.heartbeat>10000)this.lost('Hardware worker stopped responding');},1000);
            await this.inventory(generation);
            current();
            const result=await this.rpc(command,config,60000);
            current();
            await this.inventory(generation);
            current();
            if(command!=='prepare'){
                await this.stop();
                if(this.status().state!=='idle')throw Error(this.error||'Discovery helper did not release its processes');
                return result;
            }
            this.phase='ready';
            const {debugServer,debugServerHost,symbolLoadStrategy,...launch}=config;
            return {...launch,properties:hardwareProperties(elfArch(config.program),config.properties,symbolLoadStrategy),type:hardwareType,interface:String(config.interface).toLowerCase(),mdfpPath:result.mdfpPath,
                ppHardware:{target:'physical',generation:this.generation,port:result.port}};
        }catch(e){if(generation===this.generation){this.error=String(e);await this.stop(!signal?.aborted);}throw e;}
        finally{signal?.removeEventListener('abort',cancel);if(this.startup===startup)this.startup=undefined;}
    }
    private async inventory(generation=this.generation){
        if(process.platform!=='win32'||!this.profile)return;
        const job=this.job;
        if(!job||!this.workerPid)throw Error('Hardware worker has no owned Windows job');
        const snapshot=await job.snapshot(this.workerPid);
        if(generation!==this.generation||job!==this.job)throw Error('Hardware worker startup was superseded');
        for(const row of snapshot.processes)this.identities[String(row.pid)]=row.birth;
    }
    private lost(reason:string){
        if(['idle','lost','releasing'].includes(this.phase))return;
        this.error=reason;
        void this.stop(true);
    }
    fail(reason:string){this.lost(reason);}
    stop(lost=false,expectedGeneration?:number):Promise<void>{
        if(expectedGeneration!==undefined&&expectedGeneration!==this.generation)return Promise.resolve();
        if(this.phase==='releasing')return this.release;
        if(this.phase==='idle'||this.phase==='lost')return this.release;
        this.phase='releasing';
        this.startup?.abort();
        this.release=(async()=>{
            if(this.timer)clearInterval(this.timer);
            for(const p of this.pending.values()){clearTimeout(p.timer);p.reject(Error(this.error||'Hardware worker stopped'));}this.pending.clear();
            this.socket?.destroy();this.socket=undefined;this.server?.close();this.server=undefined;
            // The private job owns descendants even if a parent has exited.
            // Its handle cannot select another window or an unrelated backend.
            try{
                if(process.platform==='win32'){
                    if(this.job){await this.job.stop();this.processGuard=this.job.status();this.job=undefined;}
                }else if(this.child?.pid){process.kill(-this.child.pid,'SIGTERM');}
            }catch(e){this.error=`Hardware worker cleanup failed: ${e}`;this.phase='blocked';return;}
            this.child=undefined;this.workerPid=undefined;this.session=undefined;
            this.phase=lost?'lost':'idle';
        })();
        return this.release;
    }
    dispose(){void this.stop();for(const d of this.disposables)d.dispose();}
}
let instance:HardwareHost|undefined;
export function hardwareHost(){return instance??=new HardwareHost();}
export function hardwareStatus(){return instance?.status()||{state:'idle',generation:0};}
