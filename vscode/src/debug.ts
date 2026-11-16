/*
 * Debug on the twin: a "twin" launch configuration (or plain F5 on a
 * workspace with a build) runs the ELF on the selected twin engine paused,
 * with its loopback gdbstub, and hands VS Code a cppdbg configuration for
 * gdb-multiarch of the debug pack to attach. The board view keeps running
 * beside the debugger; when the session ends, the firmware runs on.
 *
 * Copyright (c) 2026 Clifford Swartz.
 */

import * as fs from "fs";
import * as net from "net";
import * as path from "path";
import * as vscode from "vscode";
import {createHash,randomUUID} from 'crypto';
import type { Board } from "./extension";
import {PP_MI_DEBUG_TYPE,resolveMiAdapter} from "./mi-adapter";

export interface DebugHooks {
    log: vscode.LogOutputChannel;
    port(): number | undefined;
    board(): string | undefined;
    boards(): Board[];
    pickBoard(only: (b: Board) => boolean): Promise<string | undefined>;
    open(board: string): Promise<boolean>;
    gdb(): Promise<string | undefined>;
}

const CPPTOOLS = "ms-vscode.cpptools";
const EM_ARM = 40;
const EM_AVR = 83;
let launchError:string|undefined;
export function debugLaunchError():string|undefined{return launchError;}

/* The ELF's architecture (e_machine), or undefined if not an ELF */
export function elfArch(file: string): "arm" | "avr" | undefined {
    const buf = Buffer.alloc(20);
    const fd = fs.openSync(file, "r");
    try {
        fs.readSync(fd, buf, 0, 20, 0);
    } finally {
        fs.closeSync(fd);
    }
    if (buf.readUInt32BE(0) !== 0x7f454c46) {
        return undefined;
    }
    const machine = buf.readUInt16LE(18);
    return machine === EM_ARM ? "arm" : machine === EM_AVR ? "avr"
                                                           : undefined;
}

export function boardArch(b: Board): "arm" | "avr" {
    return b.machine.startsWith("avr") ? "avr" : "arm";
}

/* The newest build in the workspace: out/** (MPLAB for VS Code), dist/** */
async function newestElf(): Promise<string | undefined> {
    const found = await vscode.workspace.findFiles(
        "{**/out/**/*.elf,**/dist/**/*.elf}", "**/node_modules/**", 200);
    let best: string | undefined;
    let bestTime = -1;
    for (const uri of found) {
        const t = fs.statSync(uri.fsPath).mtimeMs;
        if (t > bestTime) {
            best = uri.fsPath;
            bestTime = t;
        }
    }
    return best;
}

function freePort(): Promise<number> {
    return new Promise((resolve, reject) => {
        const srv = net.createServer();
        srv.once("error", reject);
        srv.listen(0, "127.0.0.1", () => {
            const port = (srv.address() as net.AddressInfo).port;
            srv.close(() => resolve(port));
        });
    });
}

interface PendingLaunch {port?:number;token:string;timer:NodeJS.Timeout;controller:AbortController;cancelled:boolean;}
const pendingLaunches=new Map<string,PendingLaunch>();
export function beginPreparedDebugLaunch(owner:string):PendingLaunch{
    let pending=pendingLaunches.get(owner);if(pending)return pending;
    const timer=setTimeout(()=>{void cancelPreparedDebugLaunch(owner).catch(()=>{});},60000);timer.unref();
    pending={token:randomUUID().replace(/-/g,''),timer,controller:new AbortController(),cancelled:false};
    pendingLaunches.set(owner,pending);return pending;
}
async function post(port: number, elf: string,
                    query: Record<string, string>, pending:PendingLaunch): Promise<any> {
    if(query.debug){
        const state=await fetch(`http://127.0.0.1:${port}/api/state`,{signal:pending.controller.signal});
        const value=state.ok?await state.json() as any:{};
        if(value.debug_protocol!==1||value.debug_launch_protocol!==1)throw Error('Update the simulator engine for cancellable owned debugger sessions.');
        if(process.platform==='win32'&&(!value.process_guard?.active||value.process_guard.kind!=='windows-job'))throw Error('Update the simulator engine for owned process cleanup.');
    }
    const bytes=fs.readFileSync(elf);
    pending.controller.signal.throwIfAborted();pending.port=port;
    const prepared=await fetch(`http://127.0.0.1:${port}/api/debug/prepare`,{method:'POST',headers:{'Content-Type':'application/json'},signal:pending.controller.signal,
        body:JSON.stringify({token:pending.token,board:query.board,port:Number(query.debug),elf_sha256:createHash('sha256').update(bytes).digest('hex'),...(query.revision===undefined?{}:{revision:Number(query.revision)})})});
    if(!prepared.ok)throw Error(await prepared.text());
    const qs = new URLSearchParams({ name: path.basename(elf), ...query,debug_token:pending.token });
    const r = await fetch(`http://127.0.0.1:${port}/api/firmware?${qs}`, {
        method: "POST", body: bytes,signal:pending.controller.signal,
    });
    if (!r.ok) {
        throw new Error(await r.text());
    }
    const value=await r.json() as any;
    if(query.debug && (!value.debug || value.debug.token!==pending.token||
       value.debug.endpoint!==`127.0.0.1:${query.debug}`||!['renode','qemu'].includes(value.debug.engine)||
       value.debug.elf_sha256!==createHash('sha256').update(bytes).digest('hex'))){
        throw Error('Simulator did not attest the requested debug ELF and loopback endpoint. Update the engine.');
    }
    return value;
}

async function finish(port:number,token:string,action='run',pending=false){
    const response=await fetch(`http://127.0.0.1:${port}/api/debug/finish`,{method:'POST',headers:{'Content-Type':'application/json'},signal:AbortSignal.timeout(15000),body:JSON.stringify({token,action,pending})});
    if(!response.ok&&response.status!==409)throw Error(await response.text());
}
export async function cancelPreparedDebugLaunch(owner:string){
    const pending=pendingLaunches.get(owner);
    if(!pending){
        const session=vscode.debug.activeDebugSession,mine=session?.configuration.ppTwin;
        if(session&&mine?.launchOwner===owner){await finish(mine.serverPort,mine.debugToken,'stop',true);await vscode.debug.stopDebugging(session);}
        return;
    }
    pending.cancelled=true;pending.controller.abort();clearTimeout(pending.timer);
    // Retain a short tombstone: a delayed resolver must not recreate this owner.
    pending.timer=setTimeout(()=>pendingLaunches.delete(owner),120000);pending.timer.unref();
    if(pending.port)await finish(pending.port,pending.token,'stop',true);
}

class TwinDebug implements vscode.DebugConfigurationProvider {
    constructor(private hooks: DebugHooks,private extensionRoot:string) {}

    provideDebugConfigurations(): vscode.DebugConfiguration[] {
        return [{
            type: "twin", request: "launch", name: "Debug on the twin",
            program: "${workspaceFolder}/out/${workspaceFolderBasename}/default.elf",
        }];
    }

    async resolveDebugConfigurationWithSubstitutedVariables(
        folder: vscode.WorkspaceFolder | undefined,
        config: vscode.DebugConfiguration,
        cancellation?: vscode.CancellationToken,
    ): Promise<vscode.DebugConfiguration | undefined> {
        // VS Code can invoke both initial/dynamic registrations in sequence.
        // A resolved cppdbg configuration must never start another twin.
        if(config.type!=='twin')return config;
        const owner=typeof config.ppLaunchOwner==='string'?config.ppLaunchOwner:randomUUID();
        const pending=beginPreparedDebugLaunch(owner);
        const listener=cancellation?.onCancellationRequested(()=>{void cancelPreparedDebugLaunch(owner).catch(e=>this.hooks.log.warn(String(e)));});
        try {
        if(cancellation?.isCancellationRequested)await cancelPreparedDebugLaunch(owner);
        pending.controller.signal.throwIfAborted();
        const h = this.hooks;
        launchError=undefined;

        let program: string | undefined = config.program;
        if (!program) {
            /* F5 with no launch.json: the workspace's newest build */
            program = await newestElf();
        }
        if (!program || !fs.existsSync(program)) {
            launchError='Firmware ELF is missing; build first or choose an existing program.';
            vscode.window.showErrorMessage(
                `Twin: no firmware to debug${program ? ` (${program})` : ""}: ` +
                "build the project, or set \"program\" to its ELF.");
            return undefined;
        }
        const arch = elfArch(program);
        if (!arch) {
            launchError='This debugger launch supports Arm/AVR ELF files only.';
            vscode.window.showErrorMessage(`Twin: ${program} is not an ELF ` +
                                           "for Arm or AVR.");
            return undefined;
        }
        /* The board: as configured, the one showing if it fits, or ask */
        const fits = (b: Board) => boardArch(b) === arch;
        const all = h.boards();
        let board: string | undefined = config.board;
        const showing = all.find((b) => b.id === h.board());
        if (!board && showing && fits(showing)) {
            board = showing.id;
        }
        board = board || await h.pickBoard(fits);
        if (!board || !(await h.open(board))) {
            launchError='Debug launch was cancelled or the simulator could not be opened.';
            return undefined;
        }
        const port = h.port();
        if (!port) {
            return undefined;
        }
        const gdb = config.gdbPath || await h.gdb();
        if (!gdb) {
            launchError='GDB was not found or setup was cancelled.';
            return undefined;
        }
        if(config.revision!==undefined&&(!Number.isInteger(config.revision)||config.revision<0||config.revision>15))throw Error('Choose silicon revision 0..15.');
        const gdbPort = await freePort();let receipt:any;
        try {
            receipt=(await post(port, program, {debug:String(gdbPort),board,...(config.revision===undefined?{}:{revision:String(config.revision)})},pending)).debug;
            if(receipt.board!==board||config.revision!==undefined&&receipt.revision!==config.revision)throw Error('Simulator debug target/revision differs from the requested board.');
        } catch (err) {
            await cancelPreparedDebugLaunch(owner).catch(()=>{});
            launchError=`The twin did not start: ${(err as Error).message}`;
            h.log.error(launchError);
            vscode.window.showErrorMessage(
                `Twin: the twin did not start: ${(err as Error).message}`);
            return undefined;
        }
        h.log.info(`[twin] debugging ${program} on ${board}, gdbstub ` +
                   `127.0.0.1:${gdbPort}`);
        const adapter=receipt.engine==='renode'?await resolveMiAdapter(this.extensionRoot,undefined,pending.controller.signal):undefined;
        if(!adapter){
        const cpptools = vscode.extensions.getExtension(CPPTOOLS);
        if (cpptools && !cpptools.isActive) {
            /* Its cppdbg adapter exists only once it is active */
            await cpptools.activate();
        }
        if (!cpptools) {
            launchError='The Microsoft C/C++ debug adapter is not installed.';
            const pick = await vscode.window.showErrorMessage(
                "Debugging on the twin uses the C/C++ extension's debugger.",
                "Install C/C++");
            if (pick) {
                await vscode.commands.executeCommand(
                    "workbench.extensions.installExtension", CPPTOOLS);
            }
            await cancelPreparedDebugLaunch(owner).catch(()=>{});
            return undefined;
        }
        }
        const stopAtEntry = config.stopAtEntry !== false;
        pending.controller.signal.throwIfAborted();
        return {
            type: adapter?PP_MI_DEBUG_TYPE:"cppdbg",
            request: "launch",
            name: config.name || "Debug on the twin",
            program,
            cwd: folder?.uri.fsPath || path.dirname(program),
            MIMode: "gdb",
            miDebuggerPath: gdb,
            miDebuggerServerAddress: `127.0.0.1:${gdbPort}`,
            ...(arch === "arm" ? { targetArchitecture: "arm" } : {}),
            stopAtConnect: false,
            launchCompleteCommand: "exec-continue",
            postRemoteConnectCommands: stopAtEntry ?
                [{ text: "-break-insert -t main", ignoreFailures: true }] : [],
            externalConsole: false,
            ...(process.env.PP_DEBUG_TRACE==='1'?{logging:{engineLogging:true,trace:true,traceResponse:true}}:{}),
            /* Ours: on termination the firmware runs on without gdb */
            ppTwin: {program,target:'simulator',...(adapter?{miAdapter:adapter.selection}:{}),engine:receipt.engine,board,revision:receipt.revision,debugToken:receipt.token,serverPort:port,launchOwner:owner},
        };
        } catch(e){
            launchError=String(e);await cancelPreparedDebugLaunch(owner).catch(()=>{});throw e;
        } finally {listener?.dispose();}
    }
}

export function registerDebug(ctx: vscode.ExtensionContext,
                              hooks: DebugHooks): void {
    const provider = new TwinDebug(hooks,ctx.extensionPath);
    const watches=new Map<string,{timer:NodeJS.Timeout;busy:boolean;failures:number}>();
    const unwatch=(id:string)=>{const watch=watches.get(id);if(watch)clearInterval(watch.timer);watches.delete(id);};
    const watchSession=(session:vscode.DebugSession,port:number,token:string)=>{
        const watch={timer:undefined as unknown as NodeJS.Timeout,busy:false,failures:0};
        const poll=async()=>{
            if(watch.busy||watches.get(session.id)!==watch)return;watch.busy=true;let lost=false;
            try{
                const response=await fetch(`http://127.0.0.1:${port}/api/state`,{signal:AbortSignal.timeout(1500)});
                if(!response.ok)throw Error('Simulator state unavailable');
                lost=(await response.json() as any).debug?.token!==token;watch.failures=0;
            }catch{lost=++watch.failures>=2&&hooks.port()!==port;}
            finally{watch.busy=false;}
            if(lost&&watches.get(session.id)===watch){
                unwatch(session.id);hooks.log.warn('[twin] owned debug process was lost or replaced; ending its session.');
                await vscode.debug.stopDebugging(session);
            }
        };
        watch.timer=setInterval(()=>{void poll().catch(e=>hooks.log.warn(String(e)));},1000);watch.timer.unref();watches.set(session.id,watch);
    };

    ctx.subscriptions.push(
        vscode.debug.registerDebugAdapterDescriptorFactory(PP_MI_DEBUG_TYPE,{
            async createDebugAdapterDescriptor(session){
                const mine=session.configuration.ppTwin,pending=pendingLaunches.get(mine?.launchOwner);
                if(mine?.target!=='simulator'||mine.engine!=='renode'||!mine.miAdapter||!pending||pending.cancelled||pending.token!==mine.debugToken)throw Error('Private MI adapter requires an owned, prepared Renode launch. Use Debug on the Twin.');
                try{
                    const adapter=await resolveMiAdapter(ctx.extensionPath,mine.miAdapter,pending.controller.signal);
                    if(!adapter)throw Error('The prepared private MI adapter is missing. Rebuild it.');
                    return new vscode.DebugAdapterExecutable(adapter.executable,[],{cwd:path.dirname(adapter.executable)});
                }catch(e){launchError=String(e);await cancelPreparedDebugLaunch(mine.launchOwner).catch(()=>{});throw e;}
            }
        }),
        vscode.debug.registerDebugConfigurationProvider("twin", provider),
        vscode.debug.registerDebugConfigurationProvider(
            "twin", provider, vscode.DebugConfigurationProviderTriggerKind.Dynamic),
        vscode.debug.onDidStartDebugSession(async s=>{
            const owner=s.configuration.ppTwin?.launchOwner,pending=pendingLaunches.get(owner);
            if(pending){
                try{
                    if(pending.cancelled||!pending.port)throw Error('Debug launch was cancelled.');
                    const claimed=await fetch(`http://127.0.0.1:${pending.port}/api/debug/claim`,{method:'POST',headers:{'Content-Type':'application/json'},signal:AbortSignal.timeout(15000),body:JSON.stringify({token:pending.token})});
                    if(!claimed.ok)throw Error(await claimed.text());
                    if(pending.cancelled)throw Error('Debug launch was cancelled while attaching.');
                    clearTimeout(pending.timer);pendingLaunches.delete(owner);
                    watchSession(s,pending.port,pending.token);
                }catch(e){await cancelPreparedDebugLaunch(owner).catch(()=>{});await vscode.debug.stopDebugging(s);hooks.log.warn(String(e));}
            }
        }),
        vscode.debug.onDidTerminateDebugSession(async (s) => {
            unwatch(s.id);
            const mine = s.configuration.ppTwin;
            if (mine?.target!=='simulator'||!mine.debugToken||!mine.serverPort) {
                return;
            }
            /* gdb's kill ends QEMU: run the firmware again, undebugged */
            try {
                await finish(mine.serverPort,mine.debugToken);
            } catch (err) {
                hooks.log.warn(`[twin] rerun after debugging: ${err}`);
            }
        }),{dispose(){for(const id of watches.keys())unwatch(id);}});
}
