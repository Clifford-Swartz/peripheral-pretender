// A hidden browser scroll must never displace one simulation drawing layer.
const fs=require('fs'),vm=require('vm'),assert=require('assert');
let source=fs.readFileSync('tools/pp_web/static/workspace.js','utf8').replace(/\r\n/g,'\n');
source=source.replace('    init,\n', '    __set(c,w,s,v){canvas=c;world=w;svg=s;view=v;}, __apply:apply, __zoomAt:zoomAt,\n    init,\n');
const context={};vm.createContext(context);vm.runInContext(source+';this.workspace=Workspace;',context);
const ws=context.workspace,attributes={};let bounds={left:172,top:140,width:1082,height:758};
const canvas={scrollTop:383,scrollLeft:47,style:{},getBoundingClientRect:()=>bounds};
const world={style:{setProperty(k,v){this[k]=v;}}},svg={setAttribute:(k,v)=>attributes[k]=v};
ws.__set(canvas,world,svg,{tx:120,ty:300,s:1.4});ws.__apply();
assert.equal(canvas.scrollTop,0);assert.equal(canvas.scrollLeft,0);
let viewBox=attributes.viewBox.split(' ').map(Number);
assert.equal(viewBox[2],1082/7);assert.equal(viewBox[3],758/7);
assert.equal(world.style.transform,'translate(120px, 300px) scale(1.4)');
assert.equal(Number(world.style['--workspace-label-scale'])*1.4,1,'bare-chip labels retain screen size');
assert.deepEqual(Array.from(ws.toWorld(362,510)),[10,10]);
for(const factor of [1.25,1.25,.8,.8,1.25]){
 canvas.scrollTop=200;canvas.scrollLeft=35;ws.__zoomAt(650,450,factor);
 assert.equal(canvas.scrollTop,0);assert.equal(canvas.scrollLeft,0);
 assert(attributes.viewBox.split(' ').map(Number).every(Number.isFinite));
}
const prior=attributes.viewBox;bounds={left:0,top:0,width:0,height:0};ws.__apply();
assert.equal(attributes.viewBox,prior,'hidden tabs retain the last valid drawing viewport');
bounds={left:172,top:140,width:800,height:500};ws.__apply();
viewBox=attributes.viewBox.split(' ').map(Number);assert.equal(viewBox[2]/viewBox[3],800/500);
console.log('Simulation viewport checks passed: stale scroll reset, zoom alignment, hidden tabs and resize.');
