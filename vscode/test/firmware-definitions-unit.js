'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs/promises'),path=require('node:path'),os=require('node:os');
const {readDefinitions}=require('../hardware-worker/definitions');
async function run(){
 const root=await fs.mkdtemp(path.join(os.tmpdir(),'pp-definitions-test-'));await fs.mkdir(path.join(root,'include/avr'),{recursive:true});await fs.mkdir(path.join(root,'xc8'));
 await fs.writeFile(path.join(root,'include/avr/ioavr64ea48.h'),'#define ADC_LEFTADJ_bm (0x10)\n ADC_SAMPNUM_ACC16_gc = (0x04<<0),\n');
 try{
  const r=await readDefinitions(path.join(root,'xc8'),'AVR64EA48',['ADC_LEFTADJ_bm','ADC_SAMPNUM_ACC16_gc','missing']);
  assert(r.supported);assert(r.definitions[0].found&&r.definitions[1].found);assert(!r.definitions[2].found);assert.equal(r.definitions[0].declarations[0].line,1);
  await assert.rejects(()=>readDefinitions(root,'../../secrets',['name']),/exact device/);await assert.rejects(()=>readDefinitions(root,'AVR64EA48',['.*']),/C identifier/);
  const other=await readDefinitions(root,'PIC32CM1216MC00048',['NAME']);assert.equal(other.supported,false);
  console.log('PASS: installed AVR macro/enum source lookup, compiler-root handling, provenance, bounded identifiers and explicit unsupported layout.');
 }finally{assert(root.startsWith(path.resolve(os.tmpdir())+path.sep));await fs.rm(root,{recursive:true,force:true});}
}
run().catch(e=>{console.error(e);process.exitCode=1;});
