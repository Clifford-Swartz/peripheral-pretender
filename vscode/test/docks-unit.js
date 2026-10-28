// Focused host bridge checks, without launching a VS Code window.
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const providers = new Map(), commands = [], disposables = [];
const disposable = () => ({dispose(){this.disposed=true;}});
const fake = {
    window:{registerWebviewViewProvider(id, provider){providers.set(id,provider);return disposable();}},
    commands:{async executeCommand(command){commands.push(command);}},
};
const exportsForTest={};
vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../out/docks.js'),'utf8'),{
    exports:exportsForTest, require(name){assert.equal(name,'vscode');return fake;},
});
let changed, port=12345;
const host=new exportsForTest.DockViews({port:()=>port, html:async(p,s)=>`surface:${s}:${p}`,
    open:async()=>true,changed(callback){changed=callback;return disposable();}});
function webview(){return {sent:[],postMessage(m){this.sent.push(m);return Promise.resolve(true);},
    onDidReceiveMessage(f){this.receive=f;return disposable();}};}
function view(){return {webview:webview(),visible:true,onDidDispose:disposable,onDidChangeVisibility:disposable};}
(async()=>{
    const inspector=view(),consoleView=view(),timeline=view(),canvas=webview();
    await providers.get('peripheralPretender.inspector').resolveWebviewView(inspector);
    await providers.get('peripheralPretender.console').resolveWebviewView(consoleView);
    await providers.get('peripheralPretender.timeline').resolveWebviewView(timeline);
    assert.equal(inspector.webview.html,'surface:inspector:12345');
    assert.equal(consoleView.webview.html,'surface:console:12345');
    assert.equal(timeline.webview.html,'surface:timeline:12345');
    assert.equal(inspector.webview.options.portMapping[0].webviewPort,12345);
    const bridge=host.attachCanvas(canvas);
    const start='01234567-0123-4567-89ab-0123456789ab';
    await inspector.webview.receive({type:'wire-state',start,connection:null});
    assert.equal(canvas.sent.at(-1).start,start);
    assert.equal(inspector.webview.sent.length,0,'sender must not receive its own state');
    const late=webview();host.attachCanvas(late);
    await late.receive({type:'tools-ready'});
    assert.equal(late.sent.at(-1).start,start,'late canvas receives the pending pin');
    await late.receive({type:'show-tool',surface:'console'});
    assert.equal(commands.at(-1),'peripheralPretender.console.focus');
    const count=commands.length;
    await late.receive({type:'show-tool',surface:'toString'});
    assert.equal(commands.length,count);
    const messages=inspector.webview.sent.length;
    await late.receive({type:'wire-state',start:'invalid',connection:null});
    assert.equal(inspector.webview.sent.length,messages);
    const html=inspector.webview.html;changed();
    assert.equal(inspector.webview.html,html,'polling does not reload tools on the same engine');
    port=undefined;changed();
    assert.match(inspector.webview.html,/Open workspace/);
    bridge.dispose();host.dispose();
    console.log('Dock bridge checks passed: view surfaces, shared port, cross-view wiring, late readiness, bounded commands, lifecycle.');
})().catch(e=>{console.error(e);process.exitCode=1;});
