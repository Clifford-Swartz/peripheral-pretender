// Circuit geometry regression: every connected pin must remain drawable.
const assert=require('assert'),fs=require('fs'),vm=require('vm');
const element=()=>({children:[],attrs:{},append(...items){this.children.push(...items)},setAttribute(k,v){this.attrs[k]=v;}});
const context={document:{createElementNS:element}};
vm.createContext(context);
vm.runInContext(fs.readFileSync('tools/pp_web/static/schematic.js','utf8')+';this.geometry=Schematic;',context);
const pins=Array.from({length:48},(_,i)=>({id:String(i),number:String(i+1),name:'PA'+i,used:true}));
const c={kind:'mcu',properties:{device:'avr64ea48'},name:'AVR64EA48',ref:'U1',pins};
const compact=context.geometry.symbol(c,false);
assert.equal(compact.pins.length,48,'connected pins past the old 16-pin cutoff stay visible');
assert.equal(new Set(compact.pins.map(p=>`${p.x},${p.y}`)).size,48,'each terminal has a unique position');
assert.equal(context.geometry.symbol({...c,pins:pins.map(p=>({...p,used:false}))},false).pins.length,8);
assert.equal(context.geometry.symbol(c,true).pins.length,48);
console.log('Circuit symbol checks passed: connected pins visible, unique terminals, collapsed and expanded geometry.');
