// Local Streamable HTTP MCP, including streamed SSE tool results.
// No redirects, ambient credentials, retries of mutations, or persistent GET stream.
export class LocalMcpHttp {
    private endpoint: string;
    private session?: string;
    private protocol = '2025-03-26';
    private nextId = 1;
    private stopped = false;
    private requests = new Set<AbortController>();
    constructor(url: string) {
        const u = new URL(url);
        if(u.protocol!=='http:' || !['localhost','127.0.0.1','[::1]'].includes(u.hostname) || u.username || u.password || u.hash)
            throw new Error('MCP HTTP must use a local http:// endpoint without credentials or fragments.');
        this.endpoint=u.href;
    }
    async initialize(): Promise<void> {
        const result=await this.request('initialize',{protocolVersion:this.protocol,capabilities:{},clientInfo:{name:'Peripheral Pretender',version:'0.21.5'}},15000) as {protocolVersion?:string};
        if(!result?.protocolVersion)throw new Error('MCP initialize did not return a protocol version.');
        this.protocol=result.protocolVersion;
        await this.send({jsonrpc:'2.0',method:'notifications/initialized'},15000);
    }
    request(method:string,params:unknown,timeout=30000):Promise<unknown>{
        return this.send({jsonrpc:'2.0',id:this.nextId++,method,params},timeout);
    }
    private async send(message:{jsonrpc:string;id?:number;method:string;params?:unknown},timeout:number):Promise<unknown>{
        if(this.stopped)throw new Error('MCP connection stopped');
        const controller=new AbortController();this.requests.add(controller);
        const timer=setTimeout(()=>controller.abort(new Error(`MCP HTTP ${message.method} timed out`)),timeout);
        let reader:ReadableStreamDefaultReader<Uint8Array>|undefined;
        try{
            const response=await fetch(this.endpoint,{method:'POST',redirect:'error',signal:controller.signal,
                headers:{'Content-Type':'application/json',Accept:'application/json, text/event-stream','MCP-Protocol-Version':this.protocol,...(this.session?{'Mcp-Session-Id':this.session}:{})},body:JSON.stringify(message)});
            if(!response.ok)throw new Error(`MCP HTTP ${response.status} on ${message.method}`);
            const session=response.headers.get('mcp-session-id');if(session)this.session=session;
            if(message.id===undefined){await response.body?.cancel();return;}
            const type=response.headers.get('content-type')||'';
            if(!type.includes('application/json')&&!type.includes('text/event-stream'))throw new Error('Unsupported MCP HTTP response content type.');
            if(!response.body)throw new Error('Empty MCP HTTP response.');
            reader=response.body.getReader();const decoder=new TextDecoder();let buffer='',bytes=0;
            const result=(raw:string):{matched:boolean;value?:unknown}=>{
                const msg=JSON.parse(raw);
                if(msg.id!==message.id)return {matched:false};
                if(msg.error)throw new Error(msg.error.message||'MCP RPC error');
                if(!Object.prototype.hasOwnProperty.call(msg,'result'))throw new Error('Invalid MCP RPC response');
                return {matched:true,value:msg.result};
            };
            for(;;){
                const chunk=await reader.read();
                if(chunk.value){bytes+=chunk.value.byteLength;if(bytes>8*1024*1024)throw new Error('MCP HTTP response exceeds 8 MiB.');}
                buffer+=decoder.decode(chunk.value,{stream:!chunk.done});
                if(type.includes('text/event-stream')){
                    let match:RegExpExecArray|null;
                    while((match=/\r?\n\r?\n/.exec(buffer))){
                        const event=buffer.slice(0,match.index);buffer=buffer.slice(match.index+match[0].length);
                        const data=event.split(/\r?\n/).filter(l=>l.startsWith('data:')).map(l=>l.slice(5).replace(/^ /,'')).join('\n');
                        if(data){const parsed=result(data);if(parsed.matched)return parsed.value;}
                    }
                }else if(chunk.done){const parsed=result(buffer);if(parsed.matched)return parsed.value;}
                if(chunk.done)throw new Error('MCP HTTP stream ended without the requested response.');
            }
        }finally{clearTimeout(timer);this.requests.delete(controller);await reader?.cancel().catch(()=>{});}
    }
    stop():void{this.stopped=true;for(const c of this.requests)c.abort(new Error('MCP connection stopped'));this.requests.clear();}
}
