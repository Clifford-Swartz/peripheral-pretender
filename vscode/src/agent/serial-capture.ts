/* Physical UART transport; no shell, project scripts or simulated serial. */
import * as cp from 'child_process';
import * as fs from 'fs';
import * as path from 'path';
import * as vscode from 'vscode';
import {promisify} from 'util';

export interface SerialConfig {usb_serial:string;baud:number;timeout_ms:number;completion_line:string;start_line?:string;expected_lines:string[];forbidden_lines:string[];max_bytes?:number}
export interface SerialResult {text:string;startup_text?:string;reason:string;bytes:number;duration_ms:number;port?:string;usb_serial?:string;start_transmission?:{bytes:number;sha256:string;duration_ms:number}}
export interface CaptureHandle {ready:Promise<{port:string;usb_serial:string}>;result:Promise<SerialResult>;start(stimulus?:Uint8Array):void;stop():Promise<void>}

export function serialByteLimit(config:Pick<SerialConfig,'max_bytes'>):number{
    const value=config.max_bytes??65536;
    if(config.max_bytes===null||typeof value!=='number'||!Number.isInteger(value)||value<1024||value>262144)throw Error('Serial max_bytes must be an integer from 1024 to 262144');
    return value;
}

export function checkTranscript(config:SerialConfig,result:SerialResult){
    const lines=result.text.replace(/\r\n?/g,'\n').split('\n').slice(0,-1);
    const missing=config.expected_lines.filter(line=>!lines.includes(line));
    const allLines=((result.startup_text??'')+result.text).replace(/\r\n?/g,'\n').split('\n').slice(0,-1);
    const forbidden=config.forbidden_lines.filter(line=>allLines.includes(line));
    const exitCodes=allLines.filter(line=>/^PP:EXIT \d+$/.test(line)).map(line=>Number(line.slice(8)));
    const exitCode=exitCodes.find(code=>code!==0)??exitCodes[0];
    const completed=lines.includes(config.completion_line);
    return {passed:result.reason==='complete'&&completed&&!missing.length&&!forbidden.length&&(exitCode===undefined||exitCode===0),
        completed,missing_lines:missing,forbidden_lines:forbidden,firmware_exit_code:exitCode};
}

function runtime(){
    const extension=path.resolve(__dirname,'../..');
    const settings=vscode.workspace.getConfiguration('peripheralPretender');
    const python=settings.get<string>('engineRoot','')?(settings.get<string>('python','')||(process.platform==='win32'?'py':'python3')):
        path.join(extension,'engine','python',process.platform==='win32'?'python.exe':'bin/python3');
    const helper=path.join(extension,'hardware-worker','serial_capture.py');
    if(!fs.existsSync(helper))throw Error('The PP serial capture helper is missing. Reinstall PP.');
    return {python,helper};
}
export async function discoverSerialPorts(){
    const {python,helper}=runtime();
    const result=await promisify(cp.execFile)(python,['-u',helper,'--list'],{windowsHide:true,timeout:10000,maxBuffer:128*1024,env:{...process.env,PYTHONNOUSERSITE:'1'}});
    return JSON.parse(result.stdout).ports as {port:string;usb_serial:string;vid:number|null;pid:number|null;description:string}[];
}
export function startSerialCapture(config:SerialConfig,signal:AbortSignal):CaptureHandle{
    signal.throwIfAborted();const outputLimit=8*serialByteLimit(config),{python,helper}=runtime();
    const child=cp.spawn(python,['-u',helper],{windowsHide:true,stdio:['pipe','pipe','pipe'],env:{...process.env,PYTHONNOUSERSITE:'1'}});
    let resolveReady!:(v:{port:string;usb_serial:string})=>void,rejectReady!:(e:Error)=>void;
    let resolveResult!:(v:SerialResult)=>void,rejectResult!:(e:Error)=>void;
    const ready=new Promise<{port:string;usb_serial:string}>((r,j)=>{resolveReady=r;rejectReady=j;});
    const result=new Promise<SerialResult>((r,j)=>{resolveResult=r;rejectResult=j;});
    // Both promises may reject during startup; attach handlers immediately.
    void ready.catch(()=>{});void result.catch(()=>{});
    let input='',stderr='',armed=false,done=false,identity:{port:string;usb_serial:string}|undefined;
    const startup=setTimeout(()=>fail(Error('Physical serial port readiness timed out')),10000);
    let captureTimer:NodeJS.Timeout|undefined;
    const fail=(e:Error)=>{rejectReady(e);rejectResult(e);child.kill();};
    child.stdout.on('data',chunk=>{
        input+=chunk.toString();if(input.length>outputLimit){fail(Error('Serial helper output exceeded its limit'));return;}
        let end;while((end=input.indexOf('\n'))>=0){
            const line=input.slice(0,end);input=input.slice(end+1);
            let m:any;try{m=JSON.parse(line);}catch{fail(Error('Invalid serial helper message'));return;}
            if(m.event==='error')fail(Error(m.error));
            else if(m.event==='ready'){
                if(String(m.usb_serial).toUpperCase()!==config.usb_serial.toUpperCase()){fail(Error('Physical serial identity changed'));return;}
                identity={port:m.port,usb_serial:m.usb_serial};clearTimeout(startup);resolveReady(identity);
            }else if(m.event==='result'&&armed){done=true;if(captureTimer)clearTimeout(captureTimer);resolveResult({...m,...identity});}
        }
    });
    child.stderr.on('data',chunk=>{stderr=(stderr+chunk.toString()).slice(-4000);});
    child.stdin.on('error',()=>{});
    child.on('error',fail);
    let resolveClosed!:()=>void;const closed=new Promise<void>(r=>{resolveClosed=r;});
    const abort=()=>fail(Error('Firmware verification cancelled'));
    signal.addEventListener('abort',abort,{once:true});
    child.on('close',code=>{
        clearTimeout(startup);if(captureTimer)clearTimeout(captureTimer);signal.removeEventListener('abort',abort);
        if(!done){const e=Error('Serial capture ended without evidence (exit '+code+'): '+stderr);rejectReady(e);rejectResult(e);}resolveClosed();
    });
    child.stdin.write(JSON.stringify(config)+'\n');
    return {ready,result,start(stimulus?:Uint8Array){signal.throwIfAborted();if(!identity||armed)throw Error('Serial capture is not ready to arm');
        if(stimulus!==undefined&&(!(stimulus instanceof Uint8Array)||stimulus.byteLength<1||stimulus.byteLength>1024))throw Error('Serial start stimulus must contain 1..1024 bytes');
        const frame=stimulus===undefined?'start\n':JSON.stringify({command:'start',write_base64:Buffer.from(stimulus).toString('base64')})+'\n';
        armed=true;captureTimer=setTimeout(()=>fail(Error('Physical serial capture timed out')),config.timeout_ms+3000);child.stdin.write(frame);
    },async stop(){
        if(child.exitCode===null)child.kill();let timer:NodeJS.Timeout|undefined;
        try{await Promise.race([closed,new Promise<never>((_,reject)=>{timer=setTimeout(()=>reject(Error('Serial helper did not exit; serial port release is unconfirmed')),3000);})]);}
        finally{if(timer)clearTimeout(timer);}
    }};
}
