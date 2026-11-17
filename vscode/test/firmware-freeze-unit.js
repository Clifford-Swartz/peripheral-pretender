'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs/promises'),path=require('node:path'),os=require('node:os'),crypto=require('node:crypto'),Module=require('node:module');
const load=Module._load;Module._load=function(id,...args){return id==='vscode'?{}:load.call(this,id,...args);};
const {FirmwareWorkflow}=require('../out/agent/firmware');Module._load=load;
const sha=b=>crypto.createHash('sha256').update(b).digest('hex'),schema='pp-qualification-freeze/1';
async function run(){
 const root=await fs.mkdtemp(path.join(os.tmpdir(),'pp-freeze-unit-')),repo=path.resolve(__dirname,'../..'),folder=path.join(root,'.pp/qualification-freezes');await fs.mkdir(folder,{recursive:true});
 const recipePath=path.join(root,'recipe.json'),program=path.join(root,'main.elf'),pointerPath=path.join(root,'.pp/qualification-freeze.json'),snapshotPath=path.join(folder,'unit.json'),archivePath=path.join(folder,'unit.zip');
 const recipe={version:1,build_task:'build',program:'main.elf',qualification_freeze:'.pp/qualification-freeze.json',target:{device:'UNIT',serial:'EXACT',tool:'dedicated',interface:'SWD'},serial:{completion_line:'PP:EXIT 0',expected_lines:['PASS']}};
 await fs.writeFile(recipePath,JSON.stringify(recipe));await fs.writeFile(program,Buffer.alloc(32,1));await fs.writeFile(path.join(root,'source.c'),'reviewed source');await fs.writeFile(archivePath,'unit archive hash container, no execution');
 let mode='',programs=0,builds=0,active=false;
 const updatePointer=async()=>fs.writeFile(pointerPath,JSON.stringify({schema,snapshot_path:'.pp/qualification-freezes/unit.json',snapshot_sha256:sha(await fs.readFile(snapshotPath))}));
 async function snapshot(){
  await fs.writeFile(path.join(root,'source.c'),'reviewed source');await fs.writeFile(program,Buffer.alloc(32,1));
  const f={schema,created_utc:'2026-01-01T00:00:00Z',workspace:root,repository_root:repo,device:'UNIT',probe_serial:'EXACT',board:'unit',revision:2,
   program_sha256:{'main.elf':sha(await fs.readFile(program))},workspace_sha256:{'source.c':sha(await fs.readFile(path.join(root,'source.c'))),'recipe.json':sha(await fs.readFile(recipePath))},
   source_sha256:{'vscode/src/agent/firmware-freeze.ts':sha(await fs.readFile(path.join(repo,'vscode/src/agent/firmware-freeze.ts')))},archive:{path:archivePath,sha256:sha(await fs.readFile(archivePath))}};
  await fs.writeFile(snapshotPath,JSON.stringify(f));await updatePointer();
 }
 const workflow=new FirmwareWorkflow({resolve:async p=>{const v=path.resolve(root,p);assert(v.startsWith(root+path.sep));return v;},task:async()=>({name:'build'}),dirty:()=>false,
  build:async()=>{builds++;await fs.writeFile(program,Buffer.alloc(32,mode==='changed-image'?2:1));
   if(mode==='changed-source')await fs.writeFile(path.join(root,'source.c'),'changed after approval');
   if(mode==='changed-pointer'){const f=JSON.parse(await fs.readFile(snapshotPath));f.created_utc='2026-01-02T00:00:00Z';await fs.writeFile(snapshotPath,JSON.stringify(f));await updatePointer();}
   return {exit_code:0};},debug:async(name,args)=>{
   if(name==='status')return {active_session:active?'owned':undefined,hardware_host:{state:active?'connected':'idle'}};
   if(name==='start_hardware'){programs++;active=true;return {started:true,active_session:'owned',sessions:[{target:'physical',session_id:'owned'}]};}
   if(name==='wait')return {current_stop:{session_id:'owned',stop_id:1}};
   if(name==='control'){assert.equal(args.session_id,'owned');active=false;}return {};
  },capture:()=>({ready:Promise.resolve({port:'unit',usb_serial:'EXACT'}),result:Promise.resolve({text:'PASS\nPP:EXIT 0\n',reason:'complete',bytes:15,duration_ms:1}),start(){},async stop(){}})});
 try{
  await assert.rejects(()=>workflow.plan(recipePath),/ENOENT/);assert.equal(programs,0);assert.equal(builds,0);
  await snapshot();let p=await workflow.plan(recipePath),r=await workflow.verify(recipePath,p.plan_id);assert.equal(r.status,'passed');assert(r.qualification_freeze.validated_at);assert.equal(programs,1);
  for(mode of ['changed-image','changed-source','changed-pointer']){await snapshot();p=await workflow.plan(recipePath);const before=programs;r=await workflow.verify(recipePath,p.plan_id);assert.equal(r.status,'incomplete');assert.match(r.error,/freeze|Qualification/i);assert.equal(programs,before,'Changed input must never reach physical launch');}
  mode='';await snapshot();p=await workflow.plan(recipePath);await fs.writeFile(path.join(root,'source.c'),'changed before build');const before=builds;r=await workflow.verify(recipePath,p.plan_id);assert.equal(r.status,'incomplete');assert.equal(builds,before);
  console.log('PASS: absent snapshot, immutable approval identity, post-build source/image/pointer mutations and pre-program validation gate.');
 }finally{assert(root.startsWith(path.resolve(os.tmpdir())+path.sep));await fs.rm(root,{recursive:true,force:true});}
}
run().catch(e=>{console.error(e);process.exitCode=1;});
