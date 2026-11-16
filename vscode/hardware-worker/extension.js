/* Private helper. Vendor extensions and native calls never run in PP's host. */
'use strict';
const net=require('node:net'),fs=require('node:fs'),vscode=require('vscode');
let socket,timer;
exports.activate=async context=>{
 const endpoint=process.env.PP_HW_ENDPOINT,token=process.env.PP_HW_TOKEN;
 if(!endpoint||!token)return;
 socket=net.connect({host:'127.0.0.1',port:Number(endpoint)});
 const send=value=>socket.write(JSON.stringify(value)+'\n');
 socket.on('connect',()=>send({token,event:'hello',pid:process.pid}));
 socket.on('error',()=>{});
 socket.on('close',()=>{clearInterval(timer);void vscode.commands.executeCommand('workbench.action.closeWindow');});
 let input='',platform,adapter;
 socket.on('data',data=>{
  input+=data.toString();
  if(input.length>1024*1024){socket.destroy();return;}
  let end;while((end=input.indexOf('\n'))>=0){
   const line=input.slice(0,end);input=input.slice(end+1);
   let request;try{request=JSON.parse(line);}catch{socket.destroy();return;}
   if(request.token!==token){socket.destroy();return;}
   if(request.command==='ping'){send({id:request.id,result:{alive:true}});continue;}
   (async()=>{
    if(!['prepare','discover','definitions'].includes(request.command))throw Error('Unknown hardware worker command');
    const core=await vscode.extensions.getExtension('microchip.mplab-extensions-core').activate();
    const platforms=await vscode.extensions.getExtension('microchip.mplab-extensions-platforms').activate();
    const service=await platforms.getService('Platforms Service');
    platform=await service.getPlatform('microchip.platform-mplab-backend');
    platform.onPlatformFailed(error=>send({event:'failed',error:String(error)}));
    if(request.command==='discover'){
     const tools=await platform.getRcpService('tool');
     if(!tools)throw Error('MPLAB tool discovery service is unavailable');
     return {tools:(await tools.getConnectedTools()).map(t=>({id:t.id,name:t.name,serial:t.serial})),
      kits:(await tools.getConnectedKits()).map(k=>({serial:k.serial,target:k.target,connected:k.connected,
       name:k.properties?.['Kit name'],interfaces:k.properties?.['Program/debug interfaces']}))};
    }
    adapter=await platform.getRcpService('mdb-core');
    if(!adapter)throw Error('MPLAB backend debug service is unavailable');
    const devices=await core.getService('Device Service');
    const pack=await devices.getLatestPack(request.config.device),device=await devices.getDevice(pack);
    if(!device.isInstalled())throw Error('Install the device pack in MPLAB before starting PP hardware debugging');
    if(request.command==='definitions')return require('./definitions').readDefinitions(device.compilerSupportDir,request.config.device,request.config.names);
    const port=await adapter.start();
    if(!Number.isInteger(port)||port<1||port>65535)throw Error('MPLAB returned an invalid debug server port');
    return {port,mdfpPath:device.compilerSupportDir};
   })().then(result=>send({id:request.id,result}),error=>send({id:request.id,error:String(error?.stack||error)}));
  }
 });
 timer=setInterval(()=>{
  let backend_fix;try{if(process.env.PP_MPLAB_BP_FIX_RECEIPT)backend_fix=JSON.parse(fs.readFileSync(process.env.PP_MPLAB_BP_FIX_RECEIPT,'utf8'));}catch{/* Class not loaded, or receipt write in progress. */}
  send({event:'heartbeat',...(backend_fix?{backend_fix}:{})});
 },1000);
 context.subscriptions.push({dispose(){clearInterval(timer);socket?.destroy();}});
};
exports.deactivate=()=>{clearInterval(timer);socket?.destroy();};
