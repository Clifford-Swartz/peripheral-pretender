import * as fs from 'fs/promises';
import * as path from 'path';
import {createHash} from 'crypto';

export function planMccTask(text:string|undefined,configPath:string,target:string){
    const data=text===undefined?{version:'2.0.0',tasks:[]}:JSON.parse(text);
    if(!Array.isArray(data.tasks))throw new Error('Workspace tasks must contain a tasks array.');
    const label=target+' - Build';
    const existing=data.tasks.filter((t:any)=>t.label===label);
    if(existing.length>1||existing.some((t:any)=>t.type!=='MPLAB-CMake'||t.configName!==target||t.configPath!==configPath))throw new Error('MCC task label already belongs to another task.');
    data.tasks=data.tasks.filter((t:any)=>t.label!==label).concat({label,type:'MPLAB-CMake',action:'fullbuild',configName:target,configPath,buildType:'debug',group:'build'});
    return {text:JSON.stringify(data,null,2)+'\n',label};
}

export async function planMccProject(text:string,projectPath:string,generatedConfig:string,applications:string[],sourceName:string,targetName:string,resolve:(p:string)=>Promise<string>){
    if(!/^[A-Za-z0-9_-]{1,48}$/.test(targetName)||targetName===sourceName)throw new Error('Choose a different target configuration name using letters, digits, underscores or hyphens.');
    const project=JSON.parse(text);
    if(!Array.isArray(project.configurations)||!Array.isArray(project.fileSets)||!Array.isArray(project.propertyGroups))throw new Error('Unsupported MPLAB project structure.');
    const source=project.configurations.filter((c:any)=>c.name===sourceName);
    if(source.length!==1)throw new Error('Choose one existing source configuration.');
    const group=project.propertyGroups.filter((g:any)=>g.name===source[0].toolchain&&g.type==='toolchain');
    if(group.length!==1)throw new Error('Source configuration must have one toolchain property group.');
    const props=group[0].properties||{};
    if(Object.keys(props).some(k=>/linker.*script/.test(k)&&props[k]))throw new Error('Custom linker script settings require manual review.');
    if(!Array.isArray(applications)||!applications.length||applications.length>100)throw new Error('Provide 1–100 handwritten application source files.');
    const config=await resolve(generatedConfig),projectDir=path.dirname(path.dirname(projectPath));
    if(path.basename(path.dirname(projectPath))!=='.vscode'||!projectPath.endsWith('.mplab.json'))throw new Error('Choose a .vscode/*.mplab.json project.');
    const sourceRoot=path.resolve(config,'../..'),packs=path.join(sourceRoot,'packs');
    if(path.basename(path.dirname(config))!=='config')throw new Error('Choose the generated src/config/<configuration> directory.');
    await resolve(path.join(config,'definitions.h'));await resolve(path.join(config,'initialization.c'));
    const all:string[]=[];
    async function walk(dir:string){
        for(const entry of await fs.readdir(dir,{withFileTypes:true})){
            if(entry.isSymbolicLink())throw new Error('Generated trees with symbolic links require manual review.');
            const p=await resolve(path.join(dir,entry.name));
            if(entry.isDirectory())await walk(p);
            else if(entry.isFile()&&/\.(?:c|cpp|h|hpp|s|ld)$/i.test(entry.name)){all.push(p);if(all.length>4096)throw new Error('Generated tree exceeds 4096 files.');}
        }
    }
    await walk(config);await walk(await resolve(packs));
    if(!all.some(p=>p.split(path.sep).includes(String(source[0].device)+'_DFP')))throw new Error('Generated device pack does not match the source configuration device.');
    const apps=await Promise.all(applications.map(p=>resolve(p)));
    if(new Set(apps).size!==apps.length||apps.some(p=>! /\.(?:c|cpp|s)$/i.test(p)))throw new Error('Choose distinct handwritten C/C++/assembly source files.');
    if(apps.some(p=>{const rel=path.relative(sourceRoot,p);return !rel.startsWith('..'+path.sep)&&!path.isAbsolute(rel);}))throw new Error('Application sources must be outside the new generated source tree.');
    const scripts=all.filter(p=>p.endsWith('.ld'));if(scripts.length!==1)throw new Error('Generated configuration must contain exactly one linker script.');
    const fileSetName='PP MCC '+targetName,groupName='PP MCC '+targetName+' toolchain';
    const existing=project.configurations.filter((c:any)=>c.name===targetName);
    if(project.configurations.some((c:any)=>c.name!==targetName&&(c.fileSet===fileSetName||c.toolchain===groupName)))throw new Error('Generated integration names are shared by another configuration. Choose another target.');
    if(existing.length>1||existing.some((c:any)=>c.fileSet!==fileSetName||c.toolchain!==groupName))throw new Error('Target already exists and is not a PP MCC integration target.');
    if(project.fileSets.some((s:any)=>s.name===fileSetName)&&!existing.length||project.propertyGroups.some((g:any)=>g.name===groupName)&&!existing.length)throw new Error('Reserved generated names already exist. Choose another target.');
    const relative=(p:string)=>path.relative(projectDir,p).split(path.sep).join('/');
    // Include generated headers/packs, but never the generator's example main.c.
    const compile=all.filter(p=>!p.endsWith('.ld')||p===scripts[0]);
    const includes=[sourceRoot,config,path.join(packs,'CMSIS'),path.join(packs,'CMSIS/CMSIS/Core/Include'),...await fs.readdir(packs).then(names=>names.filter(n=>/_DFP$/.test(n)).map(n=>path.join(packs,n))),...apps.map(p=>path.dirname(p))];
    const nextGroup=JSON.parse(JSON.stringify(group[0]));nextGroup.name=groupName;nextGroup.properties={...props};
    for(const key of ['compiler.extra-include-directories','compiler++.extra-include-directories','assembler.extra-include-directories-for-preprocessor'])nextGroup.properties[key]=[...new Set(includes)].map(relative).join(';');
    const next={...source[0],name:targetName,id:'pp_mcc_'+targetName,fileSet:fileSetName,toolchain:groupName,imagePath:'./out/pp-mcc/'+targetName+'.elf'};
    if(project.configurations.some((c:any)=>c.name!==targetName&&c.id===next.id))throw new Error('Generated configuration ID already exists.');
    project.configurations=project.configurations.filter((c:any)=>c.name!==targetName).concat(next);
    project.fileSets=project.fileSets.filter((s:any)=>s.name!==fileSetName).concat({name:fileSetName,files:[...new Set([...compile,...apps])].sort().map(relative),encoding:'UTF-8'});
    project.propertyGroups=project.propertyGroups.filter((g:any)=>g.name!==groupName).concat(nextGroup);
    const hash=createHash('sha256').update(text).update(JSON.stringify({projectPath,config,apps,sourceName,targetName}));let bytes=0;
    const applicationHashes:Record<string,string>={};
    for(const file of [...all,...apps].sort()){
        const stat=await fs.stat(file);if(!stat.isFile()||stat.size>4*1024*1024||bytes+stat.size>32*1024*1024)throw new Error('Choose source files under 4 MiB and a snapshot under 32 MiB.');
        const data=await fs.readFile(file);bytes+=data.length;if(bytes>32*1024*1024)throw new Error('Source snapshot exceeds 32 MiB.');
        hash.update(file).update(data);if(apps.includes(file))applicationHashes[file]=createHash('sha256').update(data).digest('hex');
    }
    return {text:JSON.stringify(project,null,2)+'\n',summary:{plan_id:hash.digest('hex'),source_configuration:sourceName,target_configuration:targetName,generated_configuration:config,
        application_sha256:applicationHashes,generated_files:all.length,application_files:apps,example_main_excluded:path.join(sourceRoot,'main.c'),output:next.imagePath,
        preserved_configurations:project.configurations.filter((c:any)=>c.name!==targetName).map((c:any)=>c.name),note:'Build integration only. Existing source files and MCC settings are not modified. Build and simulation must verify compatibility.'}};
}
