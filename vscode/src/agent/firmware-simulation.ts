/* Isolated runner using the configured/bundled engine, never the live bench. */
import * as cp from 'child_process';
import * as path from 'path';
import * as vscode from 'vscode';
import {serialByteLimit} from './serial-capture';
type Row=Record<string,any>;
export const MAX_SIMULATION_REQUEST_BYTES=1024*1024;

export async function simulationRequest(request:Row,signal?:AbortSignal):Promise<Row>{
    signal?.throwIfAborted();
    const frame=Buffer.from(JSON.stringify(request)+'\n','utf8');
    if(frame.length>MAX_SIMULATION_REQUEST_BYTES)throw Error('Simulator request exceeds 1 MiB');
    const outputLimit=request.action==='plan'?2*1024*1024:Math.max(2*1024*1024,16*serialByteLimit(request.serial??{}));
    const extension=path.resolve(__dirname,'../..'),settings=vscode.workspace.getConfiguration('peripheralPretender');
    const dev=settings.get<string>('engineRoot','');
    const root=dev||path.join(extension,'engine','app');
    const python=dev?(settings.get<string>('python','')||(process.platform==='win32'?'py':'python3')):
        path.join(extension,'engine','python',process.platform==='win32'?'python.exe':'bin/python3');
    return new Promise((resolve,reject)=>{
        const child=cp.spawn(python,['-u',path.join(extension,'hardware-worker','firmware_simulation.py'),root],
            {windowsHide:true,detached:process.platform!=='win32',stdio:['pipe','pipe','pipe'],env:{...process.env,PYTHONNOUSERSITE:'1'}});
        let output='',stderr='',error:Error|undefined,release:NodeJS.Timeout|undefined;
        const kill=()=>{try{if(process.platform!=='win32'&&child.pid)process.kill(-child.pid,'SIGKILL');else child.kill();}catch{}};
        const fail=(e:Error)=>{if(error)return;error=e;kill();release=setTimeout(()=>{
            const failure=Object.assign(Error(e.message+'; simulator helper exit is unconfirmed'),{cleanup_unconfirmed:true});reject(failure);
        },3000);};
        const abort=()=>fail(Error('Firmware simulation cancelled'));
        const timer=setTimeout(()=>fail(Error('Firmware simulation helper timed out')),request.action==='plan'?15000:request.simulation.timeout_ms+15000);
        signal?.addEventListener('abort',abort,{once:true});
        child.on('error',fail);child.stdin.on('error',()=>{});
        child.stdout.on('data',data=>{output+=data.toString();if(output.length>outputLimit)fail(Error('Simulator evidence exceeded its configured limit'));});
        child.stderr.on('data',data=>{stderr=(stderr+data.toString()).slice(-4096);});
        child.on('close',code=>{
            clearTimeout(timer);if(release)clearTimeout(release);signal?.removeEventListener('abort',abort);
            if(error){reject(error);return;}
            try{const reply=JSON.parse(output);if(reply.error||code!==0)throw Error(reply.error||'Simulator helper exited '+code+': '+stderr);resolve(reply.result);}
            catch(e){reject(e instanceof SyntaxError?Error('Invalid simulator evidence: '+stderr):e);}
        });
        // Keep stdin open: EOF is a parent-death signal to the helper.
        child.stdin.write(frame);
        if(signal?.aborted)abort();
    });
}
export const planSimulation=(config:Row)=>simulationRequest({action:'plan',config});
