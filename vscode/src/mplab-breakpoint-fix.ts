/* Prepare only the reviewed, isolated vendor-JVM correction. */
import * as fs from 'fs/promises';
import * as path from 'path';
import {createHash} from 'crypto';
export async function mplabBreakpointEnvironment(device:string|undefined,profile:string,original:NodeJS.ProcessEnv):Promise<NodeJS.ProcessEnv>{
    if(device!=='PIC32CM5164JH01048')return {...original};
    const root=path.resolve(__dirname,'../hardware-worker'),jar=path.join(root,'instruction-breakpoint-fix.jar');
    const manifest=JSON.parse(await fs.readFile(path.join(root,'instruction-breakpoint-fix.json'),'utf8'));
    if(manifest.id!=='mplab-debugger-fixes-5'||manifest.device!==device||manifest.jar_sha256!==createHash('sha256').update(await fs.readFile(jar)).digest('hex'))throw Error('The reviewed MPLAB debugger correction is missing or changed. Rebuild its agent before launching this device.');
    if(/["\r\n]/.test(jar))throw Error('MPLAB agent path contains unsupported characters.');
    return {...original,PP_MPLAB_BP_FIX_RECEIPT:path.join(profile,'pp-instruction-fix.json'),
        JAVA_TOOL_OPTIONS:(original.JAVA_TOOL_OPTIONS??'')+' --add-exports=java.base/jdk.internal.org.objectweb.asm=ALL-UNNAMED "-javaagent:'+jar+'"'};
}
