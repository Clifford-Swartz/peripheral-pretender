// Cosmetic orthogonal routes in bench millimetres. Electrical endpoints are immutable.
"use strict";
const WireRouter = (() => {
  const EPS = 1e-7;
  const same = (a,b) => Math.abs(a[0]-b[0])<EPS && Math.abs(a[1]-b[1])<EPS;
  const inside = (p,r) => p[0]>r.x1+EPS && p[0]<r.x2-EPS && p[1]>r.y1+EPS && p[1]<r.y2-EPS;
  function boardObstacle(t) {
    const b=t.board,v=b.view_mm||{origin:b.origin_mm,size:b.size_mm};
    const full={id:'board:'+t.key,x1:t.at[0],y1:t.at[1],x2:t.at[0]+v.size[0],y2:t.at[1]+v.size[1]};
    const body=b.package?.body_mm;
    if(b.kind!=='chip'||!Number.isFinite(body)||body<=0||!b.size_mm||!b.origin_mm)return full;
    // Package art includes pin-name margins. Only the physical body blocks
    // other jumpers; the normal routing clearance also covers its leads.
    const origin=v.origin||b.origin_mm;
    const x=t.at[0]+b.origin_mm[0]+b.size_mm[0]/2-origin[0];
    const y=t.at[1]+origin[1]-b.origin_mm[1]+b.size_mm[1]/2;
    return {id:full.id,x1:x-body/2,y1:y-body/2,x2:x+body/2,y2:y+body/2};
  }
  function crosses(a,b,r) {
    if (Math.abs(a[0]-b[0])<EPS)
      return a[0]>r.x1+EPS && a[0]<r.x2-EPS && Math.max(a[1],b[1])>r.y1+EPS && Math.min(a[1],b[1])<r.y2-EPS;
    if (Math.abs(a[1]-b[1])<EPS)
      return a[1]>r.y1+EPS && a[1]<r.y2-EPS && Math.max(a[0],b[0])>r.x1+EPS && Math.min(a[0],b[0])<r.x2-EPS;
    return true;
  }
  function simplify(points) {
    const out=[];
    for (const p of points) {
      if (out.length && same(out.at(-1),p)) continue;
      while (out.length>1) {
        const a=out.at(-2),b=out.at(-1);
        if (!((Math.abs(a[0]-b[0])<EPS && Math.abs(b[0]-p[0])<EPS && (b[1]-a[1])*(p[1]-b[1])>=0) ||
              (Math.abs(a[1]-b[1])<EPS && Math.abs(b[1]-p[1])<EPS && (b[0]-a[0])*(p[0]-b[0])>=0))) break;
        out.pop();
      }
      out.push(p.slice());
    }
    return out;
  }
  const svg = points => points.map((p,i)=>`${i?'L':'M'}${p[0]} ${p[1]}`).join('');
  class Heap {
    constructor(){this.items=[];}
    push(item){const a=this.items;let i=a.length;a.push(item);while(i){const p=(i-1)>>1;if(a[p].f<=item.f)break;a[i]=a[p];i=p;}a[i]=item;}
    pop(){const a=this.items,head=a[0],last=a.pop();if(a.length){let i=0;while(i*2+1<a.length){let c=i*2+1;if(c+1<a.length&&a[c+1].f<a[c].f)c++;if(a[c].f>=last.f)break;a[i]=a[c];i=c;}a[i]=last;}return head;}
  }
  function create(bodies, {clearance=1.2,stub=2}={}) {
    const rects=bodies.map(r=>({...r,x1:r.x1-clearance,y1:r.y1-clearance,x2:r.x2+clearance,y2:r.y2+clearance}));
    const cache=new Map(), clearCache=new Map();
    const clear=(a,b,owner=null)=>!rects.some(r=>r.id!==owner && crosses(a,b,r));
    const valid=p=>!rects.some(r=>inside(p,r));
    const length=ps=>ps.slice(1).reduce((n,p,i)=>n+Math.abs(p[0]-ps[i][0])+Math.abs(p[1]-ps[i][1]),0);
    const clean=ps=>ps.every(valid)&&ps.slice(1).every((p,i)=>clear(ps[i],p));
    function segment(a,b) {
      if (!valid(a)||!valid(b)) return null;
      if (same(a,b)) return [a];
      if ((Math.abs(a[0]-b[0])<EPS||Math.abs(a[1]-b[1])<EPS)&&clear(a,b))return [a,b];
      for (const p of [[a,[b[0],a[1]],b],[a,[a[0],b[1]],b]]) if(clean(p))return simplify(p);
      const xs=[...new Set(rects.flatMap(r=>[r.x1,r.x2]))];
      const ys=[...new Set(rects.flatMap(r=>[r.y1,r.y2]))];
      const candidates=[...xs.map(x=>[a,[x,a[1]],[x,b[1]],b]),...ys.map(y=>[a,[a[0],y],[b[0],y],b])];
      candidates.sort((p,q)=>length(p)-length(q));
      for(const ps of candidates)if(clean(ps))return simplify(ps);
      // Visibility grid on obstacle edges. This handles staggered barriers
      // that require more than the two bends of the cheap candidates.
      const xx=[...new Set([...xs,a[0],b[0],Math.min(a[0],b[0],...xs)-6,Math.max(a[0],b[0],...xs)+6])].sort((x,y)=>x-y);
      const yy=[...new Set([...ys,a[1],b[1],Math.min(a[1],b[1],...ys)-6,Math.max(a[1],b[1],...ys)+6])].sort((x,y)=>x-y);
      const w=xx.length, start=yy.indexOf(a[1])*w+xx.indexOf(a[0]), goal=yy.indexOf(b[1])*w+xx.indexOf(b[0]);
      const point=n=>[xx[n%w],yy[Math.floor(n/w)]];
      const h=n=>{const p=point(n);return Math.abs(p[0]-b[0])+Math.abs(p[1]-b[1]);};
      const heap=new Heap(), best=new Map(), previous=new Map();
      for(const dir of [0,1]){const s=start*2+dir;best.set(s,0);heap.push({s,g:0,f:h(start)});}
      let found=null,expanded=0;
      while(heap.items.length&&expanded++<100000){
        const {s,g}=heap.pop();if(g!==best.get(s))continue;
        const n=Math.floor(s/2),dir=s%2;if(n===goal){found=s;break;}
        const x=n%w,y=Math.floor(n/w),p=point(n);
        for(const [nx,ny,nd] of [[x-1,y,0],[x+1,y,0],[x,y-1,1],[x,y+1,1]]){
          if(nx<0||nx>=w||ny<0||ny>=yy.length)continue;
          const nn=ny*w+nx,q=point(nn),key=n<nn?`${p}|${q}`:`${q}|${p}`;
          let ok=clearCache.get(key);if(ok===undefined){ok=valid(q)&&clear(p,q);clearCache.set(key,ok);}
          if(!ok)continue;
          const ns=nn*2+nd,ng=g+Math.abs(q[0]-p[0])+Math.abs(q[1]-p[1])+(dir===nd?0:2);
          if(ng<(best.get(ns)??Infinity)){best.set(ns,ng);previous.set(ns,s);heap.push({s:ns,g:ng,f:ng+h(nn)});}
        }
      }
      if(found===null)return null;
      const points=[];for(let s=found;s!==undefined;s=previous.get(s))points.push(point(Math.floor(s/2)));
      return simplify(points.reverse());
    }
    function escape(p,port) {
      const own=rects.find(r=>r.id===port?.owner);
      let d=port?.direction;
      if(!d&&own){const edges=[[Math.abs(p[0]-own.x1),[-1,0]],[Math.abs(p[0]-own.x2),[1,0]],
        [Math.abs(p[1]-own.y1),[0,-1]],[Math.abs(p[1]-own.y2),[0,1]]];edges.sort((a,b)=>a[0]-b[0]);d=edges[0][1];}
      if(!d)return p;
      let reach=stub;
      if(own)reach=Math.max(reach,d[0]<0?p[0]-own.x1+.1:d[0]>0?own.x2-p[0]+.1:d[1]<0?p[1]-own.y1+.1:own.y2-p[1]+.1);
      const q=[p[0]+d[0]*reach,p[1]+d[1]*reach];
      return clear(p,q,port?.owner)&&valid(q)?q:null;
    }
    function connect(points,startPort,endPort) {
      const key=JSON.stringify([points,startPort,endPort]);if(cache.has(key))return cache.get(key);
      const a=points[0],b=points.at(-1),aa=escape(a,startPort),bb=escape(b,endPort);
      let result=null;
      if(aa&&bb){
        const stops=[aa,...points.slice(1,-1),bb], all=[a,aa];let ok=true;
        for(let i=1;i<stops.length;i++){const leg=segment(stops[i-1],stops[i]);if(!leg){ok=false;break;}all.push(...leg.slice(1));}
        if(ok){all.push(b);result=simplify(all);}
      }
      if(cache.size>3000)cache.clear();
      if(clearCache.size>200000)clearCache.clear();
      cache.set(key,result);return result;
    }
    return {connect,segment,rects,clear,escape,cache};
  }
  return {create,crosses,inside,simplify,svg,boardObstacle};
})();
if(typeof module!=="undefined")module.exports=WireRouter;
