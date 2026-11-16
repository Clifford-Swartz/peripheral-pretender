'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs/promises'),os=require('node:os'),path=require('node:path');
const {planMccProject,planMccTask}=require('../out/agent/mcc-project');
(async()=>{
 const tempRoot=await fs.realpath(os.tmpdir()),root=await fs.mkdtemp(path.join(tempRoot,'pp-mcc-integration-'));
 try{
  const projectPath=path.join(root,'.vscode/test.mplab.json'),config=path.join(root,'generated/src/config/default'),app=path.join(root,'app/main.c');
  for(const dir of [path.dirname(projectPath),config,path.dirname(app),path.join(root,'generated/src/packs/CHIP_DFP')])await fs.mkdir(dir,{recursive:true});
  for(const [file,text] of [[path.join(config,'definitions.h'),'/* generated */'],[path.join(config,'initialization.c'),'void init(void){}'],[path.join(config,'chip.ld'),'/* linker */'],[path.join(root,'generated/src/packs/CHIP_DFP/device.h'),'/* chip */'],[path.join(root,'generated/src/main.c'),'/* EXAMPLE: must not compile */'],[app,'/* HANDWRITTEN */']])await fs.writeFile(file,text);
  const project={configurations:[{name:'legacy',id:'legacy',device:'CHIP',imageType:'application',toolchain:'xc32',fileSet:'legacy',imagePath:'old.elf'}],propertyGroups:[{name:'xc32',type:'toolchain',provider:'microchip.toolchains:xc32@4.45',properties:{'compiler.extra-include-directories':'legacy'}}],fileSets:[{name:'legacy',files:['legacy/**/*']}]};
  const resolve=async p=>{const actual=await fs.realpath(p),rel=path.relative(root,actual);if(rel==='..'||rel.startsWith('..'+path.sep)||path.isAbsolute(rel))throw new Error('outside workspace');return actual;};
  const plan=await planMccProject(JSON.stringify(project),projectPath,config,[app],'legacy','migrated',resolve),next=JSON.parse(plan.text);
  assert.deepEqual(next.configurations[0],project.configurations[0]);assert.deepEqual(next.fileSets[0],project.fileSets[0]);assert.deepEqual(next.propertyGroups[0],project.propertyGroups[0]);
  const files=next.fileSets[1].files;assert(files.includes('app/main.c'));assert(!files.includes('generated/src/main.c'));assert(!files.some(f=>f.includes('legacy')));assert(files.some(f=>f.endsWith('chip.ld')));
  assert.equal(await fs.readFile(app,'utf8'),'/* HANDWRITTEN */');
  const repeated=await planMccProject(plan.text,projectPath,config,[app],'legacy','migrated',resolve);assert.equal(repeated.text,plan.text,'regeneration replaces owned entries without duplicates');
  await fs.appendFile(path.join(config,'definitions.h'),' changed');const changed=await planMccProject(JSON.stringify(project),projectPath,config,[app],'legacy','migrated',resolve);assert.notEqual(changed.summary.plan_id,plan.summary.plan_id);
  await assert.rejects(planMccProject(JSON.stringify(project),projectPath,config,[app],'legacy','legacy',resolve),/different/);
  await assert.rejects(planMccProject(JSON.stringify(project),projectPath,config,[path.join(root,'generated/src/main.c')],'legacy','migrated',resolve),/outside the new generated/);
  const collision=structuredClone(project);collision.configurations.push({name:'migrated',fileSet:'someone else'});await assert.rejects(planMccProject(JSON.stringify(collision),projectPath,config,[app],'legacy','migrated',resolve),/already exists/);
  const wrong=structuredClone(project);wrong.configurations[0].device='OTHER';await assert.rejects(planMccProject(JSON.stringify(wrong),projectPath,config,[app],'legacy','migrated',resolve),/device pack/);
  const taskInput={version:'2.0.0',inputs:[{id:'user-option'}],tasks:[{label:'User build',type:'shell',command:'existing'}]};
  const taskPlan=planMccTask(JSON.stringify(taskInput),'${workspaceFolder}/.vscode/test.mplab.json','migrated'),tasks=JSON.parse(taskPlan.text);
  assert.deepEqual(tasks.tasks[0],taskInput.tasks[0]);assert.deepEqual(tasks.inputs,taskInput.inputs);assert.equal(tasks.tasks[1].type,'MPLAB-CMake');
  assert.equal(planMccTask(taskPlan.text,'${workspaceFolder}/.vscode/test.mplab.json','migrated').text,taskPlan.text);
  assert.throws(()=>planMccTask(JSON.stringify({tasks:[{label:taskPlan.label,type:'shell'}]}),'project','migrated'),/another task/);
  console.log('PASS: MCC integration preserves legacy targets/application bytes, excludes example main, tracks source snapshots, rejects collisions/devices and regenerates without duplicates.');
 }finally{
  if(path.dirname(root)!==tempRoot||!path.basename(root).startsWith('pp-mcc-integration-'))throw new Error('Unexpected test cleanup path');
  await fs.rm(root,{recursive:true,force:true});
 }
})().catch(e=>{console.error(e);process.exitCode=1;});
