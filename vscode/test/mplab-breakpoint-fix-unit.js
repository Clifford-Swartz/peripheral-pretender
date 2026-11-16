'use strict';
const assert=require('node:assert/strict'),path=require('node:path'),fs=require('node:fs/promises'),crypto=require('node:crypto');
const {mplabBreakpointEnvironment}=require('../out/mplab-breakpoint-fix');
async function run(){
 const original={JAVA_TOOL_OPTIONS:'-Xmx512m',KEEP:'original'},profile=path.resolve('profile with spaces');
 for(const device of [undefined,'AVR64EA48','PIC32CM5164JH01100'])assert.deepEqual(await mplabBreakpointEnvironment(device,profile,original),original);
 const env=await mplabBreakpointEnvironment('PIC32CM5164JH01048',profile,original);assert.equal(original.JAVA_TOOL_OPTIONS,'-Xmx512m');assert.equal(env.KEEP,'original');assert(env.JAVA_TOOL_OPTIONS.startsWith('-Xmx512m '));assert.match(env.JAVA_TOOL_OPTIONS,/"-javaagent:.*instruction-breakpoint-fix\.jar"/);assert.equal(env.PP_MPLAB_BP_FIX_RECEIPT,path.join(profile,'pp-instruction-fix.json'));
 const manifest=JSON.parse(await fs.readFile(path.resolve(__dirname,'../hardware-worker/instruction-breakpoint-fix.json'),'utf8'));
 const source=await fs.readFile(path.resolve(__dirname,'../hardware-worker/java/InstructionBreakpointFix.java'));assert.equal(crypto.createHash('sha256').update(source).digest('hex'),manifest.source_sha256);
 const cause=await fs.readFile(path.resolve(__dirname,'../hardware-worker/java/NativeWatchpointCause.java'));assert.equal(crypto.createHash('sha256').update(cause).digest('hex'),manifest.cause_source_sha256);
 assert.equal(manifest.original_class_sha256,'ae4a977a95d0eeb105b1e6bdd4a508d39311ec43dfc86f9fa20bab3d63e2a883');
 console.log('PASS: reviewed JVM correction integrity, source provenance, existing JVM options preserved, exact-device scope and unique profile receipt.');
}
run().catch(e=>{console.error(e);process.exitCode=1;});
