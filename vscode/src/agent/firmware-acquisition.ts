/* Explicit saved-recipe UART challenge and owned debugger-release evidence. */
import {createHash,randomBytes} from 'crypto';
type Row=Record<string,any>;
const hash=(b:Uint8Array)=>createHash('sha256').update(b).digest('hex');
export function acquisitionPlan(value:unknown,engine?:string,expressions:unknown[]=[]){
    if(value===undefined)return undefined;
    const v=value as Row;
    if(!v||typeof v!=='object'||Array.isArray(v)||Object.keys(v).some(k=>!['debugger','echo_prefix','delay_ms','simulation_delay_ms'].includes(k)))throw Error('Supply a bounded acquisition object');
    if(!['attached','released'].includes(v.debugger))throw Error('Acquisition debugger must be attached or released');
    if(typeof v.echo_prefix!=='string'||!v.echo_prefix.trim()||v.echo_prefix.length>256||/[\r\n]/.test(v.echo_prefix))throw Error('Supply a complete challenge echo_prefix');
    for(const key of ['delay_ms','simulation_delay_ms'])if(typeof v[key]!=='number'||!Number.isInteger(v[key])||v[key]<1||v[key]>1000)throw Error('Acquisition delays must be integers from 1 to 1000 ms');
    if(engine&&engine!=='renode')throw Error('Saved UART challenge simulation requires Renode');
    if(v.debugger==='released'&&expressions.length)throw Error('Debugger expressions cannot run after debugger release');
    return {debugger:v.debugger,echo_prefix:v.echo_prefix,delay_ms:v.delay_ms,simulation_delay_ms:v.simulation_delay_ms};
}
export function challenge(){
    const nonce=randomBytes(16).toString('hex'),payload=Buffer.from(nonce+'\n');
    return {nonce,payload,stimulus:{bytes:payload.length,sha256:hash(payload)}};
}
export function checkChallenge(serial:Row,nonce:string,prefix:string,physical:boolean){
    if(!/^[0-9a-f]{32}$/.test(nonce))throw Error('Invalid acquisition nonce');
    const payload=Buffer.from(nonce+'\n'),receipt=physical?serial.start_transmission:serial.uart_stimulus;
    const echoed=serial.text.replace(/\r\n?/g,'\n').split('\n').filter((s:string)=>s===prefix+nonce).length===1;
    const transmitted=receipt?.bytes===payload.length&&receipt.sha256===hash(payload);
    return {passed:echoed&&transmitted,echoed,transmitted};
}
export function releasedState(state:Row,generation:number){
    const host=state?.hardware_host;
    if(!Number.isInteger(generation)||state?.active_session||host?.generation!==generation||host.state!=='idle'||host.process_guard?.stopped!==true||host.process_guard.observed_processes!==0)throw Error('Owned debugger release is unconfirmed; UART challenge was not armed');
}
export function delay(ms:number,signal:AbortSignal){
    signal.throwIfAborted();
    return new Promise<void>((resolve,reject)=>{
        const abort=()=>{clearTimeout(timer);reject(Error('Firmware verification cancelled'));};
        const timer=setTimeout(()=>{signal.removeEventListener('abort',abort);resolve();},ms);
        signal.addEventListener('abort',abort,{once:true});
    });
}
export function validateAcquisitionEvidence(plan:Row,report:Row){
    if(!plan.acquisition)return;
    const a=report.acquisition,p=plan.acquisition;
    if(!a||JSON.stringify(a.policy)!==JSON.stringify(p)||!/^[0-9a-f]{32}$/.test(a.nonce)||
       a.stimulus?.bytes!==33||a.stimulus.sha256!==hash(Buffer.from(a.nonce+'\n'))||a.target_execution!=='verified_by_fresh_uart_challenge')throw Error('Saved acquisition identity or target-execution evidence changed');
    if(!checkChallenge(report.serial,a.nonce,p.echo_prefix,true).passed)throw Error('Physical challenge or transmission evidence is incomplete');
    if(plan.simulation){
        const receipt=report.simulation?.runner?.uart_stimulus;
        if(!report.simulation?.serial||!checkChallenge({...report.simulation.serial,uart_stimulus:receipt},a.nonce,p.echo_prefix,false).passed||
           receipt.delay_s!==p.simulation_delay_ms/1000||receipt.transport!=='Renode console WriteChar queue')throw Error('Simulation challenge evidence is incomplete');
    }
    const time=(v:unknown)=>typeof v==='string'?Date.parse(v):NaN;
    if(![a.resumed_at,a.capture_started_at,a.completed_at].every(v=>Number.isFinite(time(v)))||time(a.resumed_at)>time(a.capture_started_at)||time(a.capture_started_at)>time(a.completed_at))throw Error('Acquisition timestamps are incomplete or unordered');
    if(p.debugger==='released'){
        if(a.detach_result?.requested!=='detach'||a.detach_result.target_execution!=='not_verified')throw Error('Detach result must leave target execution unverified');
        releasedState(a.detach_result,report.hardware_host?.generation);
        releasedState(a.release_status,report.hardware_host?.generation);
        if(![a.release_requested_at,a.release_confirmed_at].every(v=>Number.isFinite(time(v)))||time(a.resumed_at)>time(a.release_requested_at)||time(a.release_requested_at)>time(a.release_confirmed_at)||time(a.release_confirmed_at)>time(a.capture_started_at))throw Error('UART challenge did not follow verified release');
    }
}
