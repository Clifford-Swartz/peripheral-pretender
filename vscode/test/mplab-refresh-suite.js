// Inspect official exported service capabilities in an isolated test host.
'use strict';
const vscode=require('vscode'),fs=require('node:fs/promises');
const methods=value=>{const names=new Set();for(let p=value;p&&p!==Object.prototype;p=Object.getPrototypeOf(p))for(const n of Object.getOwnPropertyNames(p))if(n!=='constructor'&&typeof Object.getOwnPropertyDescriptor(p,n)?.value==='function')names.add(n);return [...names].sort();};
async function run(){
 const report={};
 try{
  const api=await vscode.extensions.getExtension('microchip.mplab-extensions-core').activate();
  report.core_methods=methods(api);
  const services=await api.getServices();report.services=services.map(s=>({name:s.serviceName,version:s.apiVersion,methods:methods(s)}));
  const project=services.find(s=>s.serviceName==='Project Service');
  if(project){report.manager_methods=methods(project.manager);report.project_ids=project.getProjects();if(report.project_ids[0])report.project_methods=methods(project.getProject(report.project_ids[0]));}
  report.ok=true;
 }catch(e){report.error=String(e.stack);report.ok=false;throw e;}
 finally{await fs.writeFile(process.env.PP_MPLAB_REFRESH_RESULT,JSON.stringify(report,null,2));}
}
module.exports={run};
