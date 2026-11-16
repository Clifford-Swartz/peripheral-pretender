'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs/promises'),path=require('node:path'),os=require('node:os'),Module=require('node:module');
async function run(){
 const root=await fs.mkdtemp(path.join(os.tmpdir(),'pp-edit-test-')),filename=path.join(root,'adc.c');
 let text='start\r\nADC0.CTRLF = ADC_LEFTADJ_bm;\r\nADC0.MUXNEG = 0;\r\nend\r\n',version=1;
 await fs.writeFile(filename,text);const uri={fsPath:filename,scheme:'file'},disposable=()=>({dispose(){}});
 const doc={uri,eol:2,isDirty:false,get version(){return version;},get lineCount(){return text.split(/\r?\n/).length;},getText:()=>text};
 class Position{constructor(line,character){this.line=line;this.character=character;}}
 class Range{constructor(start,end){this.start=start;this.end=end;}}
 class Edit{edits=[];replace(uri,range,text){this.edits.push({uri,range,text});}}
 const offset=pos=>{const lines=text.split('\r\n');return lines.slice(0,pos.line).reduce((n,line)=>n+line.length+2,0)+pos.character;};
 const vscode={Position,Range,WorkspaceEdit:Edit,Uri:{file:p=>({fsPath:p,scheme:'file'})},workspace:{isTrusted:true,workspaceFolders:[{uri:{fsPath:root,scheme:'file'}}],textDocuments:[doc],getWorkspaceFolder:()=>({uri:{fsPath:root}}),openTextDocument:async()=>doc,applyEdit:async edit=>{for(const e of edit.edits){text=text.slice(0,offset(e.range.start))+e.text+text.slice(offset(e.range.end));}version++;doc.isDirty=true;return true;}},window:{showTextDocument:async()=>{}},debug:{registerDebugAdapterTrackerFactory:disposable,onDidStartDebugSession:disposable,onDidTerminateDebugSession:disposable},tasks:{onDidEndTask:disposable,onDidEndTaskProcess:disposable}};
 const load=Module._load;Module._load=function(id,...args){return id==='vscode'?vscode:load.call(this,id,...args);};const {WorkspaceTools}=require('../out/agent/workspace');Module._load=load;
 const tools=new WorkspaceTools();
 try{
  const read=JSON.parse((await tools.call('workspace_read_file',{path:'adc.c'})).text);assert.equal(read.eol,'CRLF');
  let r=await tools.call('workspace_replace_text',{path:'adc.c',version:read.version,old_text:'ADC0.CTRLF = ADC_LEFTADJ_bm;\nADC0.MUXNEG = 0;',new_text:'ADC0.CTRLF = 0;\nADC0.MUXNEG = 0;'});
  assert(!r.isError,r.text);assert(text.includes('ADC0.CTRLF = 0;\r\nADC0.MUXNEG = 0;'));assert(!text.replace(/\r\n/g,'').includes('\n'));
  r=await tools.call('workspace_replace_text',{path:'adc.c',version:1,old_text:'start',new_text:'changed'});assert(r.isError&&/document changed/i.test(r.text));
  text='same\r\nsame\r\n';version++;
  r=await tools.call('workspace_replace_text',{path:'adc.c',version,old_text:'same\n',new_text:'changed\n'});assert(r.isError&&/exactly once/.test(r.text));
  console.log('PASS: source edits accept normalized line endings, preserve Windows CRLF, reject stale versions and retain unique-match protection.');
 }finally{tools.dispose();assert(root.startsWith(path.resolve(os.tmpdir())+path.sep));await fs.rm(root,{recursive:true,force:true});}
}
run().catch(e=>{console.error(e);process.exitCode=1;});
