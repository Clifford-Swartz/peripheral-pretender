/* Read-only native service inspection; no programming or debug session. */
'use strict';
const fs=require('node:fs/promises'),vscode=require('vscode');
async function run(){
 const report={};const {hardwareHost}=require('../out/hardware'),{discoverSerialPorts}=require('../out/agent/serial-capture');
 try{
  await vscode.workspace.getConfiguration('peripheralPretender').update('watch',false,vscode.ConfigurationTarget.Global);
  report.ports=await discoverSerialPorts();report.hardware=await hardwareHost().discover();report.state=hardwareHost().status();
  report.definitions=await hardwareHost().definitions('AVR64EA48',['ADC_LEFTADJ_bm','ADC_SAMPNUM_ACC16_gc']);
  if(!report.definitions.supported||!report.definitions.definitions.every(d=>d.found))throw Error('Expected installed AVR header definitions');
  if(report.state.state!=='idle'||vscode.debug.activeDebugSession)throw Error('Discovery must leave the helper idle and no debug session');
  report.ok=true;
 }catch(e){report.ok=false;report.error=String(e.stack);throw e;}
 finally{await hardwareHost().stop();await fs.writeFile(process.env.PP_HARDWARE_RESULT,JSON.stringify(report,null,2));}
}
module.exports={run};
