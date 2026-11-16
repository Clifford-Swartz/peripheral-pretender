type Result={text:string;isError:boolean};
type Call=(name:string,args:Record<string,unknown>)=>Promise<Result>;

/** Verify vendor symbol writes and distinguish generation requests from completion. */
export async function callMcc(name:string,args:Record<string,unknown>,call:Call):Promise<Result>{
    const result=await call(name,args);
    if(result.isError)return result;
    if(name==='mcp__mplab__mcc_generate_code'){
        return {text:JSON.stringify({status:'REQUESTED',vendor_response:result.text,completed:false,
            next:'MCC generation is asynchronous. Inspect generated source changes and build the affected configuration before claiming success.'}),isError:false};
    }
    if(name!=='mcp__mplab__mcc_symbol_values'||args.action!=='set')return result;
    const symbols=Array.isArray(args.symbols)?args.symbols.filter((s):s is string=>typeof s==='string'):[];
    const expected=symbols.map(s=>{const i=s.indexOf('=');return {name:s.slice(0,i).trim(),value:s.slice(i+1).trim()};});
    if(!expected.length||expected.some(s=>!s.name))return {text:'MCC write returned without verifiable symbol assignments. Inspect the configuration.',isError:true};
    const readback=await call(name,{action:'get',component:args.component,symbols:expected.map(s=>s.name)});
    if(readback.isError)return {text:JSON.stringify({verified:false,write:result.text,readback:readback.text}),isError:true};
    const values=new Map<string,unknown>();
    const pattern=/Symbol: ([^\r\n]+)\r?\nValue: ([^\r\n]*)\r?\nSuccess: true/g;
    let match:RegExpExecArray|null;
    while((match=pattern.exec(readback.text))){
        try{const parsed=JSON.parse(match[2]);values.set(match[1],parsed&&typeof parsed==='object'&&'value'in parsed?parsed.value:parsed);}
        catch{values.set(match[1],match[2]);}
    }
    const verified=expected.every(s=>values.has(s.name)&&String(values.get(s.name))===s.value);
    return {text:JSON.stringify({verified,write:result.text,readback:readback.text,
        ...(!verified?{note:'Requested values were not confirmed. Inspect readback before another change.'}:{})}),isError:!verified};
}
