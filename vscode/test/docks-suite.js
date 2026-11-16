// Runs inside a disposable VS Code profile, with only this extension loaded.
const assert=require('assert');
const path=require('path');
const vscode=require('vscode');
async function run(){
    const extension=vscode.extensions.getExtension('cliffordswartz.peripheral-pretender');
    assert(extension);
    await vscode.workspace.getConfiguration('peripheralPretender').update('watch',false,vscode.ConfigurationTarget.Global);
    const api=await extension.activate();
    await vscode.commands.executeCommand('peripheralPretender.open','chip-avr64ea48-tqfp48');
    const port=api.port();assert(port);
    const html=await (await fetch(`http://127.0.0.1:${port}/`)).text();
    assert.match(html,/panels\.js/);
    for(const command of ['showInspector','showConsole','showTimeline']){
        await vscode.commands.executeCommand('peripheralPretender.'+command);
    }
    const elf=path.join(extension.extensionPath,'engine/app/firmware/avr-hello/build/blinky.elf');
    const body=require('fs').readFileSync(elf);
    assert((await fetch(`http://127.0.0.1:${port}/api/firmware?name=blinky.elf`,{method:'POST',body})).ok);
    await vscode.commands.executeCommand('workbench.action.closePanel');
    const state=await (await fetch(`http://127.0.0.1:${port}/api/bench`)).json();
    assert(state.boards[0].running,'closing instruments must not stop firmware');
    await vscode.commands.executeCommand('peripheralPretender.showConsole');
    const control=async(action)=>fetch(`http://127.0.0.1:${port}/api/request`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({type:'firmware-control',action})});
    assert((await control('stop')).ok);
    assert(!(await (await fetch(`http://127.0.0.1:${port}/api/bench`)).json()).boards[0].running);
    assert((await control('restart')).ok);
    assert((await (await fetch(`http://127.0.0.1:${port}/api/bench`)).json()).boards[0].running);
    await vscode.commands.executeCommand('peripheralPretender.stop');
    console.log('[dock suite] all native views resolved; closing tools preserved firmware; selected-target stop/restart passed');
}
module.exports={run};
