'use strict';
const assert=require('node:assert/strict'),path=require('node:path'),Module=require('node:module');
const load=Module._load;Module._load=function(id,...args){return id==='vscode'?{}:load.call(this,id,...args);};
const {FirmwareSetup}=require('../out/agent/firmware-setup'),{describeTask,projectTasks,selectTask}=require('../out/agent/tasks'),{workspaceTools}=require('../out/agent/workspace');Module._load=load;
async function run(){
 const simulationSchema=workspaceTools.find(t=>t.name==='firmware_setup_preview').inputSchema.properties.simulation;
 assert(simulationSchema.properties.revision,'Confirmed silicon revision must be expressible through the public tool schema');
 assert.deepEqual(simulationSchema.properties.execution.required,['mips','max_block_size']);
 const root=path.resolve('test-project');let revision=1,planVersion=1,files={exists:false,dirty:false},ports=[{port:'COM8',usb_serial:'SERIAL'}],writes=0;
 let configs=[{configuration_id:'config',project_root:root,project:'ADC',configuration:'debug',device:'AVR64EA48',program:path.join(root,'out/main.elf'),interface:'UPDI',task_ids:['build']}];
 let tasks=[{task_id:'build',type:'MPLAB-CMake',label:'debug - Build',source:'ADC'}];
 let probes=[{serial:'SERIAL',tool:'PKOB nano',device:'AVR64EA48',interfaces:['UPDI']}];
 const setup=new FirmwareSetup({
  local:async()=>({snapshot_id:String(revision),configurations:configs,tasks,metadata:[]}),hardware:async()=>({probes,ports}),ports:async()=>ports,
  resolve:async p=>path.resolve(root,p),file:async()=>({...files}),write:async(_p,text)=>{writes++;files={exists:true,dirty:true,sha256:'pending'};return {version:2,dirty:true,text};},
  recipe:async recipe=>{assert(recipe.serial.expected_lines?.length);assert(recipe.serial.completion_line);return {plan_id:'verification'+planVersion};},
 });
 let facts=await setup.discover();assert.deepEqual(facts.requires_user_input,['expected_lines','completion_line']);assert.equal(writes,0);
 const args=()=>({discovery_id:facts.discovery_id,expected_lines:['test PASS'],completion_line:'DONE'});
 let preview=await setup.preview(args());assert.equal(preview.recipe.target.serial,'SERIAL');assert.equal(preview.recipe.build_task_id,'build');assert.equal(writes,0);assert(setup.approval(preview.setup_id).recipe.serial.expected_lines.includes('test PASS'));
 let applied=await setup.apply(preview.setup_id);assert.equal(applied.saved,false);assert.equal(writes,1);await assert.rejects(()=>setup.apply(preview.setup_id),/preview/);
 files={exists:true,dirty:false,sha256:'saved',version:2};facts=await setup.discover();preview=await setup.preview(args());files.sha256='human-edit';await assert.rejects(()=>setup.apply(preview.setup_id),/recipe changed/i);assert.equal(writes,1);
 files={exists:false,dirty:false};facts=await setup.discover();preview=await setup.preview(args());revision++;await assert.rejects(()=>setup.apply(preview.setup_id),/metadata or build tasks changed/);assert.equal(writes,1);
 facts=await setup.discover();preview=await setup.preview({...args(),simulation:{board:'ev66e56a'}});assert.equal(preview.recipe.simulation.board,'ev66e56a');assert.equal(preview.recipe.simulation.engine,'renode');planVersion++;await assert.rejects(()=>setup.apply(preview.setup_id),/simulator changed/);assert.equal(writes,1);
 preview=await setup.preview({...args(),simulation:{board:'ev66e56a',engine:'qemu'}});assert.equal(preview.recipe.simulation.engine,'qemu');
 const simulation={board:'ev29g58a',engine:'renode',revision:2,execution:{mips:8,max_block_size:1}};
 preview=await setup.preview({...args(),simulation});assert.deepEqual(preview.recipe.simulation,simulation);
 facts=await setup.discover();preview=await setup.preview(args());ports=[];await assert.rejects(()=>setup.apply(preview.setup_id),/UART disappeared/);ports=[{port:'COM8',usb_serial:'SERIAL'}];
 configs.push({...configs[0],configuration_id:'second'});facts=await setup.discover();await assert.rejects(()=>setup.preview(args()),/project configuration/);configs=configs.slice(0,1);
 probes=[{...probes[0],device:'PIC32CM1216MC00048'}];facts=await setup.discover();await assert.rejects(()=>setup.preview(args()),/compatible connected probe/);
 probes=[{serial:'SERIAL',tool:'PKOB nano',device:'AVR64EA48',interfaces:['UPDI']},{serial:'SECOND',tool:'PKOB nano',device:'AVR64EA48',interfaces:['UPDI']}];facts=await setup.discover();await assert.rejects(()=>setup.preview(args()),/compatible connected probe/);
 preview=await setup.preview({...args(),probe_serial:'SERIAL'});assert.equal(preview.recipe.target.serial,'SERIAL');
 await assert.rejects(()=>setup.preview({...args(),probe_serial:'SERIAL',interface:'SWD'}),/compatible debug interface/);
 await assert.rejects(()=>setup.preview({...args(),probe_serial:'SERIAL',config_path:'.vscode/tasks.json'}),/recipe destination/);
 tasks.push({task_id:'other-project',type:'MPLAB-CMake',label:'Build',source:'OTHER'});facts=await setup.discover();await assert.rejects(()=>setup.preview({...args(),task_id:'other-project',probe_serial:'SERIAL'}),/does not build/);
 // Native providers can return both unresolved and resolved copies of a task.
 const scope={uri:{fsPath:root}},a={name:'Build',source:'A',scope,definition:{type:'MPLAB-CMake',configName:'debug'}},resolved={...a,execution:{command:'official'}};
 assert.equal(projectTasks([a,resolved]).length,1);assert.equal(selectTask([a,resolved],'Build'),resolved);
 const b={...a,source:'B'};assert.throws(()=>selectTask([a,b],'Build'),/duplicate labels/);assert.equal(selectTask([a,b],'Build',describeTask(b).task_id),b);
 assert.equal(describeTask(a).task_id,describeTask({...a,definition:{configName:'debug',type:'MPLAB-CMake'}}).task_id);
 console.log('PASS: setup auto-selection, exact task identity, preview-only behavior, undoable apply contract, stale/manual edit protection, unplugged UART, incompatible device/interface, ambiguity and duplicate native tasks.');
}
run().catch(e=>{console.error(e);process.exitCode=1;});
