/* Session-scoped instruction/data breakpoints. Native DAP lists retain priority. */
import {randomUUID} from 'crypto';
type Kind='instruction'|'data';
type Row=Record<string,any>;
type Send=(command:string,args:Row)=>Promise<any>;
const command=(kind:Kind)=>kind==='instruction'?'setInstructionBreakpoints':'setDataBreakpoints';
const identity=(kind:Kind,row:Row)=>kind==='instruction'?JSON.stringify([row.instructionReference,row.offset??0]):String(row.dataId);
const equivalent=(kind:Kind,a:Row,b:Row)=>identity(kind,a)===identity(kind,b)&&
    ['condition','hitCondition','mode',...(kind==='data'?['accessType']:[])].every(k=>(a[k]??'')===(b[k]??''));
interface Entry {id:string;kind:Kind;enabled:boolean;request:Row;description:string;binding:Row;}
interface Group {manual:Row[];bindings:Row[];version:number;synced:boolean;touched:boolean;}
interface Pending {kind:Kind;version:number;native:boolean;count:number;owned:Map<string,number>;conflicts:Set<string>;}
export class TargetBreakpoints {
    private entries=new Map<string,Entry>();
    private groups:Record<Kind,Group>={instruction:{manual:[],bindings:[],version:0,synced:true,touched:false},data:{manual:[],bindings:[],version:0,synced:true,touched:false}};
    private pending=new Map<number,Pending>();
    private requests=new WeakSet<object>();private responses=new WeakSet<object>();private events=new WeakSet<object>();
    private nonce=randomUUID();private serial:Promise<unknown>=Promise.resolve();
    constructor(private changed:()=>void=()=>{}){}
    rows(){return [...this.entries.values()].map(e=>({id:e.id,kind:e.kind,origin:'pp-target',enabled:e.enabled,description:e.description,...e.request,binding:{...e.binding}}));}
    manual(){return (['instruction','data'] as Kind[]).flatMap(kind=>this.groups[kind].manual.map((request,i)=>({kind,origin:'native-dap',...request,binding:{...this.groups[kind].bindings[i]}})));}
    synchronization(){return (['instruction','data'] as Kind[]).filter(k=>this.groups[k].touched).map(kind=>({kind,synchronized:this.groups[kind].synced}));}
    blocked(){return this.synchronization().some(g=>!g.synchronized)||[...this.entries.values()].some(e=>e.enabled&&(!e.binding.verified||e.binding.pending));}
    has(id:string){return this.entries.has(id);}
    private enqueue<T>(fn:()=>Promise<T>):Promise<T>{const next=this.serial.then(fn);this.serial=next.catch(()=>{});return next;}
    async add(kind:Kind,request:Row,description:string,send:Send){
        return this.enqueue(async()=>{
            const id=randomUUID();this.entries.set(id,{id,kind,enabled:true,request:{...request},description,binding:{pending:true,verified:false}});this.changed();
            try{await this.flush(kind,send);}catch(e){throw Error(`Target breakpoint ${id} needs synchronization: ${String(e)}`);}
            return this.rows().find(e=>e.id===id)!;
        });
    }
    async change(id:string,enabled:boolean|undefined,send:Send){
        return this.enqueue(async()=>{
            const entry=this.entries.get(id);if(!entry)throw Error('Choose a target breakpoint ID in this session.');
            if(enabled===undefined)this.entries.delete(id);else entry.enabled=enabled;
            this.changed();await this.flush(entry.kind,send);return {id,removed:enabled===undefined,enabled,synchronization:this.synchronization()};
        });
    }
    async sync(send:Send){return this.enqueue(async()=>{for(const kind of ['instruction','data'] as Kind[])if(this.groups[kind].touched)await this.flush(kind,send);return this.synchronization();});}
    private async flush(kind:Kind,send:Send){
        const group=this.groups[kind];group.touched=true;group.synced=false;
        try{await send(command(kind),{breakpoints:[],_ppTargetBreakpoint:this.nonce});}
        catch(e){group.synced=false;for(const entry of this.entries.values())if(entry.kind===kind)entry.binding={pending:false,verified:false,message:String(e)};this.changed();throw e;}
    }
    onRequest(message:any){
        if(message.type!=='request'||!['setInstructionBreakpoints','setDataBreakpoints'].includes(message.command)||this.requests.has(message))return;
        this.requests.add(message);
        const kind:Kind=message.command==='setInstructionBreakpoints'?'instruction':'data',group=this.groups[kind],args=message.arguments??(message.arguments={});
        const native=args._ppTargetBreakpoint!==this.nonce;
        if(!native)delete args._ppTargetBreakpoint;
        else group.manual=(args.breakpoints??[]).map((r:Row)=>({...r}));
        const merged=group.manual.map(r=>({...r})),owned=new Map<string,number>(),conflicts=new Set<string>();
        for(const entry of this.entries.values())if(entry.kind===kind&&entry.enabled){
            const same=merged.findIndex(r=>identity(kind,r)===identity(kind,entry.request));
            if(same>=0&&!equivalent(kind,merged[same],entry.request)){
                conflicts.add(entry.id);entry.binding={pending:false,verified:false,message:'An existing breakpoint at this location has different settings. Preserve it; disable or remove the PP breakpoint or resolve the conflict manually.'};
            }else{owned.set(entry.id,same>=0?same:merged.push({...entry.request})-1);entry.binding={pending:true,verified:false};}
        }
        group.synced=false;group.bindings=group.manual.map(()=>({pending:true,verified:false}));
        const version=++group.version;this.pending.set(message.seq,{kind,version,native,count:group.manual.length,owned,conflicts});
        // Make the DAP default explicit, as native VS Code instruction entries do.
        args.breakpoints=kind==='instruction'?merged.map(row=>({offset:0,...row})):merged;this.changed();
    }
    onResponse(message:any){
        if(message.type!=='response'||this.responses.has(message))return;
        const request=this.pending.get(message.request_seq);if(!request)return;
        this.responses.add(message);this.pending.delete(message.request_seq);
        const group=this.groups[request.kind],rows=message.body?.breakpoints??[],binding=(i:number)=>({pending:false,verified:message.success===true&&rows[i]?.verified===true,...rows[i],...(message.success!==true?{verified:false,message:message.message??'Breakpoint request failed'}:{})});
        if(group.version===request.version){
            group.synced=message.success===true;
            group.bindings=group.manual.map((_,i)=>binding(i));
            for(const [id,i] of request.owned){const entry=this.entries.get(id);if(entry)entry.binding=binding(i);}
            this.changed();
        }
        // VS Code expects one reply per native UI request, in original order.
        // Owned entries are visible in PP's separate target-breakpoint view.
        if(request.native&&message.body)message.body.breakpoints=Array.from({length:request.count},(_,i)=>rows[i]??{verified:false,message:'Adapter omitted this breakpoint binding'});
    }
    onEvent(message:any){
        if(message.type!=='event'||message.event!=='breakpoint'||this.events.has(message)||message.body?.breakpoint?.id===undefined)return;
        this.events.add(message);const bp=message.body.breakpoint;
        for(const entry of this.entries.values())if(entry.binding.id===bp.id)entry.binding={...entry.binding,...bp,pending:false,verified:message.body.reason!=='removed'&&bp.verified===true};
        for(const group of Object.values(this.groups))for(let i=0;i<group.bindings.length;i++)if(group.bindings[i].id===bp.id)group.bindings[i]={...group.bindings[i],...bp,pending:false,verified:message.body.reason!=='removed'&&bp.verified===true};
        this.changed();
    }
}
