// Reuse the user's authorized JAC connection in memory; never copy/log its key.
'use strict';
const fs=require('node:fs/promises'),http=require('node:http'),path=require('node:path'),os=require('node:os'),{Readable}=require('node:stream');
async function main(){
 const config=JSON.parse(await fs.readFile(process.env.PP_PROVIDER_CONFIG||path.join(os.homedir(),'.jac/config.json'),'utf8'));
 const key=config.openrouterApiKey;if(typeof key!=='string'||!key)throw new Error('Existing JAC OpenRouter connection has no API key.');
 const requested=String(process.env.PP_PROXY_MODEL||config.lastModel||'').replace(/^or:/,'');
 const catalog=await fetch('https://openrouter.ai/api/v1/models',{headers:{Authorization:'Bearer '+key}});if(!catalog.ok)throw new Error('OpenRouter model catalog HTTP '+catalog.status);
 const models=(await catalog.json()).data||[];let model=models.find(m=>m.id===requested);
 if(process.env.PP_PROXY_MODEL&&!model)throw new Error('Explicit acceptance model is not in the provider catalog.');
 if(!model)for(const id of config.favoriteModels||[]){model=models.find(m=>m.id===String(id).replace(/^or:/,''));if(model)break;}
 if(!model)throw new Error('The configured remote model is not in the provider catalog.');
 const maxRequests=Number(process.env.PP_PROXY_MAX_REQUESTS||50);
 if(!Number.isInteger(maxRequests)||maxRequests<1||maxRequests>200)throw new Error('PP_PROXY_MAX_REQUESTS must be 1..200.');
 let requests=0;const controllers=new Set();
 const server=http.createServer(async(req,res)=>{
  try{
   if(req.url==='/__stop'){for(const c of controllers)c.abort();res.end('stopped');server.close(()=>process.exit(0));return;}
   if(req.method!=='POST'||!req.url.endsWith('/chat/completions')){res.writeHead(404);res.end();return;}
   if(++requests>maxRequests){res.writeHead(429);res.end('Acceptance request budget reached');return;}
   let raw='';for await(const chunk of req){raw+=chunk;if(raw.length>4*1024*1024)throw new Error('Acceptance request too large');}
   const body=JSON.parse(raw);body.model=model.id;body.max_tokens=4096;
   const controller=new AbortController();controllers.add(controller);res.on('close',()=>controller.abort());const timer=setTimeout(()=>controller.abort(),120000);
   try{
    const upstream=await fetch('https://openrouter.ai/api/v1/chat/completions',{method:'POST',headers:{Authorization:'Bearer '+key,'Content-Type':'application/json'},body:JSON.stringify(body),signal:controller.signal});
    res.writeHead(upstream.status,{'Content-Type':upstream.headers.get('content-type')||'application/json'});
    if(upstream.body)await new Promise((resolve,reject)=>{const stream=Readable.fromWeb(upstream.body);stream.on('error',reject);res.on('finish',resolve);res.on('close',resolve);stream.pipe(res);});else res.end();
   }finally{clearTimeout(timer);controllers.delete(controller);}
  }catch(error){if(!res.headersSent)res.writeHead(502);res.end(String(error.message).split(key).join('[redacted]'));}
 });
 await new Promise(r=>server.listen(0,'127.0.0.1',r));
 const info={endpoint:`http://127.0.0.1:${server.address().port}/v1/chat/completions`,model:model.id,provider:'existing JAC OpenRouter connection',pid:process.pid};
 await fs.writeFile(process.env.PP_PROXY_READY,JSON.stringify(info,null,2));console.log(JSON.stringify(info));
}
main().catch(e=>{console.error(e.message);process.exitCode=1;});
