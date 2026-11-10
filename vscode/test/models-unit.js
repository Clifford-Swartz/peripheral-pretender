const assert=require('assert'),http=require('http');
const {modelCatalog}=require('../out/agent/models');
(async()=>{
 let mode='ok';const server=http.createServer((req,res)=>{
  assert.equal(req.url,'/api/v1/models');assert.equal(req.headers.authorization,'Bearer test-key');
  if(mode==='error'){res.writeHead(401);res.end('secret test-key');return;}
  res.setHeader('Content-Type','application/json');
  res.end(JSON.stringify(mode==='empty'?{data:[]}:mode==='invalid'?{}:{data:[{id:'plain',name:'A plain model',supported_parameters:[]},{id:'tools',name:'Z tool model',supported_parameters:['tools'],context_length:12345},{id:'local'},{id:'tools',name:'Z tool model',supported_parameters:['tools']},{name:'invalid'}]}));
 });
 await new Promise(r=>server.listen(0,'127.0.0.1',r));
 try{
  const url=`http://127.0.0.1:${server.address().port}/api/v1/chat/completions`;
  const models=await modelCatalog(url,'test-key');assert.equal(models.length,3);assert.equal(models[0].id,'tools');assert.equal(models.find(m=>m.id==='plain').tools,false);assert.equal(models.find(m=>m.id==='local').tools,undefined);
  mode='error';await assert.rejects(modelCatalog(url,'test-key'),e=>e.message.includes('401')&&!e.message.includes('test-key'));
  mode='empty';await assert.rejects(modelCatalog(url,'test-key'),/no models/);
  mode='invalid';await assert.rejects(modelCatalog(url,'test-key'),/catalog/);
  console.log('Model catalog checks passed: endpoint, auth, search fields, all models retained, tool-capable ordering, deduplication, empty/malformed catalogs, credential-safe errors.');
 }finally{server.closeAllConnections();await new Promise(r=>server.close(r));}
})().catch(e=>{console.error(e);process.exitCode=1;});
