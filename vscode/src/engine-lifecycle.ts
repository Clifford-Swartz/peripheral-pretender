import * as cp from 'child_process';

export interface EngineProcess {
    proc?:cp.ChildProcess;poll?:NodeJS.Timeout;closed?:boolean;guarded?:boolean;
}

export function observeEngineExit(engine:EngineProcess,exited:(code:number|null)=>void){
    engine.proc?.once('exit',code=>{
        engine.closed=true;clearInterval(engine.poll);engine.poll=undefined;
        exited(code);
    });
}

export function stopEngineProcess(engine:EngineProcess){
    engine.closed=true;clearInterval(engine.poll);engine.poll=undefined;
    const proc=engine.proc;
    if(!proc||proc.exitCode!==null||proc.signalCode!==null)return;
    if(process.platform==='win32'&&!engine.guarded&&proc.pid){
        // Compatibility for an explicitly configured older engine checkout.
        // New CLI engines own a Windows job and only need their own handle killed.
        cp.execFile('taskkill',['/T','/F','/PID',String(proc.pid)],{windowsHide:true},()=>{});
    }else proc.kill();
}
