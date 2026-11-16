// Focused host bridge checks, without launching a VS Code window.
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const providers = new Map(), commands = [], disposables = [];
const disposable = () => ({dispose(){this.disposed=true;}});
let saveUri;const writes=[];
const fake = {
    workspace:{workspaceFolders:[],fs:{async writeFile(uri,data){writes.push({uri,data});}}},
    window:{async showSaveDialog(){return saveUri;},registerWebviewViewProvider(id, provider){providers.set(id,provider);return disposable();}},
    commands:{async executeCommand(command){commands.push(command);}},
};
const requests=[];
let rejectRequest=false;
const exportsForTest={};
vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../out/docks.js'),'utf8'),{
    AbortSignal,
    fetch:async(url,options)=>{requests.push({url,options});return {ok:!rejectRequest,text:async()=>"choose two different pins",headers:{get:()=>'attachment; filename="board-manufacturing.zip"'},arrayBuffer:async()=>new Uint8Array([80,75,3,4]).buffer};},
    exports:exportsForTest, require(name){assert.equal(name,'vscode');return fake;},
});
let changed, port=12345;const opened=[];
const host=new exportsForTest.DockViews({port:()=>port, html:async(p,s)=>`surface:${s}:${p}`,
    open:async()=>true,openDesign:async(...args)=>opened.push(args),changed(callback){changed=callback;return disposable();}});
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
    await late.receive({type:'open-design',view:'pcb',beside:true});
    assert.equal(opened[0][0],'pcb');assert.equal(opened[0][1],true);assert.equal(opened[0][2],late);
    await late.receive({type:'open-design',view:'arbitrary'});assert.equal(opened.length,1);
    const before=canvas.sent.length;
    await late.receive({type:'wire-state',start,connection:null});
    assert.equal(canvas.sent.length,before+1,'all design canvases stay subscribed');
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
    await late.receive({type:'engine-request',id:'1',request:{type:'circuit-edit',action:'connect',a:start,b:start}});
    assert.equal(requests.at(-1).url,'http://127.0.0.1:12345/api/request');
    assert.equal(JSON.parse(requests.at(-1).options.body).type,'circuit-edit');
    assert.equal(late.sent.at(-1).type,'engine-response');
    assert.equal(late.sent.at(-1).error,undefined);
    await late.receive({type:'engine-request',id:'pcb',request:{type:'pcb-edit',action:'outline',width:50,height:40}});
    assert.equal(JSON.parse(requests.at(-1).options.body).type,'pcb-edit');
    assert.equal(late.sent.at(-1).error,undefined);
    rejectRequest=true;
    await late.receive({type:'engine-request',id:'2',request:{type:'circuit-edit',action:'undo'}});
    assert.equal(late.sent.at(-1).error,'choose two different pins');
    const requestCount=requests.length;
    await late.receive({type:'engine-request',id:'3',request:{type:'arbitrary',url:'https://example.com'}});
    assert.equal(requests.length,requestCount,'unapproved request types never reach the network');
    rejectRequest=false;
    await late.receive({type:'pcb-export',id:'export-cancel',mode:'review'});
    assert.equal(late.sent.at(-1).result.cancelled,true);
    assert.equal(writes.length,0,'cancelled save never writes');
    saveUri={fsPath:'C:/test/board.zip'};
    await late.receive({type:'pcb-export',id:'export-save',mode:'fabrication'});
    assert.equal(writes.length,1);assert.equal(writes[0].data.length,4);
    assert.equal(late.sent.at(-1).result.path,'C:/test/board.zip');
    const exported=requests.length;
    await late.receive({type:'pcb-export',id:'export-bad',mode:'../private'});
    assert.equal(requests.length,exported,'export modes cannot become arbitrary URLs');
    rejectRequest=true;
    await late.receive({type:'pcb-export',id:'export-blocked',mode:'fabrication'});
    assert.equal(writes.length,1,'blocked export never writes');
    assert.equal(late.sent.at(-1).error,'choose two different pins');
    const html=inspector.webview.html;changed();
    assert.equal(inspector.webview.html,html,'polling does not reload tools on the same engine');
    port=undefined;changed();
    assert.match(inspector.webview.html,/Open workspace/);
    bridge.dispose();host.dispose();
    console.log('Dock bridge checks passed: view surfaces, shared port, cross-view wiring, late readiness, bounded commands, lifecycle.');
})().catch(e=>{console.error(e);process.exitCode=1;});
