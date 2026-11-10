/* Live provider catalog. Copyright 2026 Clifford Swartz. MIT. */
export interface CatalogModel {id:string;name:string;tools:boolean|undefined;context?:number}
export async function modelCatalog(endpoint:string,key?:string):Promise<CatalogModel[]> {
    const url=new URL(endpoint);url.pathname=url.pathname.replace(/\/chat\/completions$/,'/models');
    const response=await fetch(url,{headers:key?{Authorization:'Bearer '+key}:{},signal:AbortSignal.timeout(20000)});
    if(!response.ok)throw new Error(`Could not load models (${response.status}). Check the provider and API key, then retry.`);
    const body=await response.json() as {data?:Array<{id?:unknown;name?:unknown;supported_parameters?:unknown;context_length?:unknown}>};
    if(!Array.isArray(body.data))throw new Error('The provider did not return a model catalog.');
    const found=new Map<string,CatalogModel>();
    for(const m of body.data){
        if(typeof m.id!=='string'||!m.id.trim())continue;
        found.set(m.id,{id:m.id,name:typeof m.name==='string'?m.name:m.id,tools:Array.isArray(m.supported_parameters)?m.supported_parameters.includes('tools'):undefined,context:typeof m.context_length==='number'?m.context_length:undefined});
    }
    if(!found.size)throw new Error('The provider returned no models. Retry after checking your provider settings.');
    return [...found.values()].sort((a,b)=>Number(b.tools===true)-Number(a.tools===true)||a.name.localeCompare(b.name));
}
