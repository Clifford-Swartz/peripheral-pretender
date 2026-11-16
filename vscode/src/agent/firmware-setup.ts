/* Preview and apply a recipe from discovered facts and explicit expectations. */
import * as path from 'path';
import {fingerprint} from './tasks';
import {canonicalInterface} from './firmware-discovery';

type Row=Record<string,any>;
interface Dependencies {
    local():Promise<Row>;hardware():Promise<Row>;ports():Promise<Row[]>;
    resolve(input:string):Promise<string>;
    file(input:string):Promise<Row>;
    write(input:string,text:string,previous:Row):Promise<Row>;
    recipe(recipe:Row,destination:string):Promise<Row>;
}
export class FirmwareSetup {
    private discoveries=new Map<string,Row>();
    private previews=new Map<string,Row>();
    constructor(private deps:Dependencies){}
    async discover(){
        const local=await this.deps.local();let hardware:Row={probes:[],ports:[]},hardwareError:string|undefined;
        try{hardware=await this.deps.hardware();}catch(e){hardwareError=String((e as Error).message);}
        const settled=await this.deps.local();
        const facts={...settled,...hardware,hardware_error:hardwareError};
        const id=fingerprint(facts),snapshot={...facts,discovery_id:id,captured_at:Date.now()};
        this.discoveries.set(id,snapshot);if(this.discoveries.size>8)this.discoveries.delete(this.discoveries.keys().next().value!);
        return {...snapshot,requires_user_input:['expected_lines','completion_line'],note:'Discovery does not build, program, or write a recipe. Select an explicit configuration/task/probe when choices are ambiguous.'};
    }
    private snapshot(id:unknown){
        const snapshot=this.discoveries.get(String(id));
        if(!snapshot||Date.now()-snapshot.captured_at>30*60*1000)throw Error('Run firmware_discover again; its snapshot is missing or expired.');
        return snapshot;
    }
    private one(rows:Row[],selected:unknown,key:string,label:string):Row{
        const matches=selected===undefined?rows:rows.filter(r=>String(r[key]).toUpperCase()===String(selected).toUpperCase());
        if(matches.length!==1)throw Error('Choose one '+label+' from firmware_discover; found '+matches.length+' candidates.');
        return matches[0];
    }
    async preview(a:Row){
        const facts=this.snapshot(a.discovery_id),local=await this.deps.local();
        if(local.snapshot_id!==facts.snapshot_id)throw Error('Project metadata or tasks changed. Run firmware_discover again.');
        if(local.metadata?.some((m:Row)=>m.dirty))throw Error('Save MPLAB project metadata before setting up verification.');
        const configuration=this.one(facts.configurations,a.configuration_id,'configuration_id','project configuration');
        if(!configuration.program)throw Error('The selected configuration does not declare an ELF imagePath.');
        const task=this.one(facts.tasks.filter((t:Row)=>a.task_id||configuration.task_ids.includes(t.task_id)),a.task_id,'task_id','build task');
        if(task.type==='MPLAB-CMake'&&!configuration.task_ids.includes(task.task_id))throw Error('The selected native task does not build this project configuration.');
        let compatible=facts.probes.filter((p:Row)=>!p.device||String(p.device).toUpperCase()===configuration.device.toUpperCase());
        if(a.probe_serial===undefined&&configuration.probe_serial){const bound=compatible.filter((p:Row)=>p.serial.toUpperCase()===String(configuration.probe_serial).toUpperCase());if(bound.length)compatible=bound;}
        const probe=this.one(compatible,a.probe_serial,'serial','compatible connected probe');
        const iface=canonicalInterface(a.interface??configuration.interface??(probe.interfaces.length===1?probe.interfaces[0]:undefined));
        if(!iface||probe.interfaces.length&&!probe.interfaces.includes(iface))throw Error('Choose a compatible debug interface from the project/probe metadata.');
        const usbSerial=a.usb_serial??probe.serial;
        const port=this.one(facts.ports,usbSerial,'usb_serial','physical UART USB serial');
        const destination=await this.deps.resolve(a.config_path??path.join(configuration.project_root,'.pp','firmware-test.json'));
        if(!/^(?:firmware-test|.+\.firmware-test)\.json$/i.test(path.basename(destination)))throw Error('Choose firmware-test.json or a name ending in .firmware-test.json for the recipe destination.');
        const recipe:Row={version:1,build_task:task.label,build_task_id:task.task_id,program:configuration.program,
            target:{device:configuration.device,tool:probe.tool,serial:probe.serial,interface:iface},
            serial:{usb_serial:port.usb_serial,baud:a.baud??115200,timeout_ms:a.timeout_ms??15000,
                completion_line:a.completion_line,expected_lines:a.expected_lines,...(a.start_line===undefined?{}:{start_line:a.start_line}),
                ...(a.forbidden_lines===undefined?{}:{forbidden_lines:a.forbidden_lines})},
            ...(a.debug_expressions===undefined?{}:{debug_expressions:a.debug_expressions}),
            ...(a.simulation===undefined?{}:{simulation:a.simulation&&typeof a.simulation==='object'&&!Array.isArray(a.simulation)?{engine:'renode',...a.simulation}:a.simulation})};
        const plan=await this.deps.recipe(recipe,destination),previous=await this.deps.file(destination);
        if(previous.dirty)throw Error('The recipe has unsaved edits. Save it or choose another destination.');
        const text=JSON.stringify(recipe,null,2)+'\n',id=fingerprint({discovery:facts.discovery_id,recipe,destination,previous});
        const preview={setup_id:id,discovery_id:facts.discovery_id,snapshot_id:facts.snapshot_id,config_path:destination,recipe,text,previous,
            selection:{project:configuration.project,configuration:configuration.configuration,task:task.label,probe,uart:port},plan_id:plan.plan_id};
        this.previews.set(id,preview);if(this.previews.size>8)this.previews.delete(this.previews.keys().next().value!);
        return {setup_id:id,config_path:destination,recipe,simulation:plan.simulation,selection:preview.selection,replaces_existing:!!previous.exists,saved:false,note:'Review this recipe, then firmware_setup_apply applies it as an undoable unsaved edit. Save explicitly before verification.'};
    }
    async apply(id:unknown){
        const preview=this.previews.get(String(id));if(!preview)throw Error('Run firmware_setup_preview before applying a setup.');
        this.snapshot(preview.discovery_id);
        const local=await this.deps.local();if(local.snapshot_id!==preview.snapshot_id)throw Error('Project metadata or build tasks changed. Discover and preview again.');
        const current=await this.deps.file(preview.config_path);
        if(fingerprint(current)!==fingerprint(preview.previous)||current.dirty)throw Error('The recipe changed after preview. Preview again; manual edits were preserved.');
        const ports=await this.deps.ports();if(ports.filter(p=>String(p.usb_serial).toUpperCase()===preview.recipe.serial.usb_serial.toUpperCase()).length!==1)throw Error('The selected physical UART disappeared or became ambiguous. Discover again.');
        const plan=await this.deps.recipe(preview.recipe,preview.config_path);
        if(plan.plan_id!==preview.plan_id)throw Error('Firmware plan or simulator changed after preview. Preview again.');
        const applied=await this.deps.write(preview.config_path,preview.text,preview.previous);
        this.previews.delete(String(id));
        return {config_path:preview.config_path,...applied,saved:false,next:'Save this recipe, then use firmware_plan and firmware_verify.'};
    }
    approval(id:unknown){
        const preview=this.previews.get(String(id));if(!preview)throw Error('Preview the firmware setup before applying it.');
        return {setup_id:preview.setup_id,config_path:preview.config_path,selection:preview.selection,recipe:preview.recipe,replaces_existing:!!preview.previous.exists};
    }
}
