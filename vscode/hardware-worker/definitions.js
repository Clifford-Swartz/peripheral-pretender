/* Read installed AVR header definitions; never evaluate them as target values. */
'use strict';
const fs=require('node:fs/promises'),path=require('node:path');
exports.readDefinitions=async(root,device,names)=>{
 if(!/^[A-Za-z0-9_]{1,64}$/.test(device)||!Array.isArray(names)||!names.length||names.length>16||names.some(n=>!/^[_A-Za-z][_A-Za-z0-9]{0,95}$/.test(n)))throw Error('Use an exact device and up to sixteen C identifier names');
 root=await fs.realpath(root);
 // XC8's compiler-support directory is a child of its device-pack root.
 if(path.basename(root).toLowerCase()==='xc8')root=await fs.realpath(path.dirname(root));
 const filename=path.join(root,'include','avr','io'+device.toLowerCase()+'.h');
 let actual;
 try{actual=await fs.realpath(filename);}catch(e){if(e.code==='ENOENT')return {supported:false,device,reason:'This installed pack has no supported AVR device-header layout',definitions:[]};throw e;}
 const relative=path.relative(root,actual);
 if(relative==='..'||relative.startsWith('..'+path.sep)||path.isAbsolute(relative))throw Error('Device header escaped its installed pack');
 const stat=await fs.stat(actual);if(!stat.isFile()||stat.size>4*1024*1024)throw Error('Device header must be a file under 4 MiB');
 const lines=(await fs.readFile(actual,'utf8')).split(/\r?\n/);
 return {supported:true,device,source:actual,definitions:names.map(name=>{
  const pattern=new RegExp('(?:^\\s*#\\s*define\\s+'+name+'(?:\\s|\\()|^\\s*'+name+'\\s*=)');
  const found=lines.flatMap((line,i)=>pattern.test(line)?[{line:i+1,text:lines.slice(i,Math.min(i+2,lines.length)).join('\n').slice(0,1000)}]:[]).slice(0,4);
  return {name,found:!!found.length,declarations:found};
 }),note:'These are installed compiler-header declarations, not runtime measurements.'};
};
