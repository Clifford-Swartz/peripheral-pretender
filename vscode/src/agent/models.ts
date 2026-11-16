/* Live provider catalog. Copyright 2026 Clifford Swartz. MIT. */
export interface CatalogModel {id:string;name:string;tools:boolean|undefined;context?:number;created?:number;intelligence?:number;frontier?:boolean}
const frontierLabs=new Set(['anthropic','openai','google','x-ai','deepseek','moonshotai','z-ai']);
export function rankModels(models:CatalogModel[]):CatalogModel[] {
    // One leading chat/tool model per lab keeps the shortlist useful and diverse.
    // Prefer published catalog benchmarks, then recency when scores are absent.
    const leaders=new Map<string,CatalogModel>();
    const compare=(a:CatalogModel,b:CatalogModel)=>(b.intelligence??-1)-(a.intelligence??-1)||(b.created??0)-(a.created??0)||a.name.localeCompare(b.name);
    for(const model of models){
        model.frontier=false;
        const lab=model.id.split('/')[0];
        if(!frontierLabs.has(lab)||model.tools!==true||model.id.includes(':'))continue;
        const previous=leaders.get(lab);
        if(!previous||compare(model,previous)<0)leaders.set(lab,model);
    }
    for(const model of leaders.values())model.frontier=true;
    return models.sort((a,b)=>Number(!!b.frontier)-Number(!!a.frontier)||
        (a.frontier&&b.frontier?compare(a,b):Number(b.tools===true)-Number(a.tools===true)||a.name.localeCompare(b.name)));
}
export async function modelCatalog(endpoint:string,key?:string):Promise<CatalogModel[]> {
    const url=new URL(endpoint);url.pathname=url.pathname.replace(/\/chat\/completions$/,'/models');
    const response=await fetch(url,{headers:key?{Authorization:'Bearer '+key}:{},signal:AbortSignal.timeout(20000)});
    if(!response.ok)throw new Error(`Could not load models (${response.status}). Check the provider and API key, then retry.`);
    const body=await response.json() as {data?:Array<{id?:unknown;name?:unknown;supported_parameters?:unknown;context_length?:unknown;created?:unknown;benchmarks?:{artificial_analysis?:{intelligence_index?:unknown}};architecture?:{output_modalities?:unknown}}>};
    if(!Array.isArray(body.data))throw new Error('The provider did not return a model catalog.');
    const found=new Map<string,CatalogModel>();
    for(const m of body.data){
        if(typeof m.id!=='string'||!m.id.trim())continue;
        const score=m.benchmarks?.artificial_analysis?.intelligence_index;
        const textOutput=!Array.isArray(m.architecture?.output_modalities)||m.architecture.output_modalities.includes('text');
        found.set(m.id,{id:m.id,name:typeof m.name==='string'?m.name:m.id,tools:Array.isArray(m.supported_parameters)?m.supported_parameters.includes('tools')&&textOutput:undefined,context:typeof m.context_length==='number'?m.context_length:undefined,
            created:typeof m.created==='number'?m.created:undefined,intelligence:typeof score==='number'&&Number.isFinite(score)?score:undefined});
    }
    if(!found.size)throw new Error('The provider returned no models. Retry after checking your provider settings.');
    return rankModels([...found.values()]);
}
