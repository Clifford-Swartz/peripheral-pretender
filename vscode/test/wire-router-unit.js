const assert=require('node:assert/strict');
const R=require('../../tools/pp_web/static/wire-router.js');
function check(points,rects){
  assert(points,'a clear route must exist');
  for(let i=1;i<points.length;i++){
    const a=points[i-1],b=points[i];
    assert(a[0]===b[0]||a[1]===b[1],'only orthogonal segments');
    assert(!rects.some(r=>R.crosses(a,b,r)),'no component or clearance crossed');
  }
}
const wall={id:'wall',x1:40,y1:-10,x2:60,y2:10};
const router=R.create([wall]);
const points=router.connect([[0,0],[100,0]]);
check(points,router.rects);
assert.deepEqual(points[0],[0,0]);assert.deepEqual(points.at(-1),[100,0]);
assert.equal(router.connect([[0,0],[100,0]]),points,'unchanged geometry uses the route cache');
const maze=R.create([
  {id:'top',x1:-5,y1:-5,x2:15,y2:-4},
  {id:'left',x1:-5,y1:-5,x2:-4,y2:15},
  {id:'right',x1:4,y1:-5,x2:5,y2:5},
  {id:'bottom',x1:-5,y1:4,x2:1,y2:5},
],{clearance:.5});
check(maze.segment([0,0],[20,0]),maze.rects);
const ports=R.create([{id:'part',x1:0,y1:0,x2:10,y2:10},wall]);
const escaped=ports.connect([[10,5],[80,5]],{owner:'part',direction:[1,0]});
assert.deepEqual(escaped[0],[10,5]);assert.deepEqual(escaped.at(-1),[80,5]);
check(escaped.slice(1),ports.rects);
assert(escaped[1][0]>10,'leave the pin outward before bending');
const tied=[[0,0],[20,-20],[30,-20],[100,0]],original=JSON.stringify(tied);
check(router.connect(tied),router.rects);
assert.equal(JSON.stringify(tied),original,'zip-tie endpoints are not changed');
assert.equal(router.connect([[0,0],[50,0],[100,0]]),null,'a tie inside a component is reported, not crossed');
assert(!R.svg(points).includes('NaN'));
const fs=require('node:fs');
const qfn=JSON.parse(fs.readFileSync('tools/pp_web/boards/chip-pic32cm5164jh01048-qfn48/board.json','utf8'));
const chip={key:'b1',at:[0,0],board:qfn};
const leadBody={id:'part:r1',x1:20.2,y1:6.4,x2:29.8,y2:9.6};
const pin28=qfn.package.pins.find(p=>p.number==='28');
const from=[pin28.at_mm[0],qfn.size_mm[1]-pin28.at_mm[1]],to=[17,8];
const oldGeometry=R.create([{id:'board:b1',x1:0,y1:0,x2:15.7,y2:15.7},leadBody]);
assert.equal(oldGeometry.connect([from,to],{owner:'board:b1'},{owner:'part:r1',direction:[-1,0]}),null,'retain the package-margin reproducer');
const packageRouter=R.create([R.boardObstacle(chip),leadBody]);
const packageRoute=packageRouter.connect([from,to],{owner:'board:b1'},{owner:'part:r1',direction:[-1,0]});
assert(packageRoute,'a visible jumper can leave the package pin through its label margin');
check(packageRoute.slice(1),packageRouter.rects);
assert.deepEqual(packageRoute[0],from);assert.deepEqual(packageRoute.at(-1),to);
const moved={...chip,at:[20,30]};
assert.deepEqual(R.boardObstacle(moved),{id:'board:b1',x1:24.35,y1:34.35,x2:31.35,y2:41.35});
const devBoard={key:'b2',at:[5,8],board:{kind:'board',origin_mm:[0,40],size_mm:[80,40],view_mm:{origin:[-5,50],size:[100,60]}}};
assert.deepEqual(R.boardObstacle(devBoard),{id:'board:b2',x1:5,y1:8,x2:105,y2:68},'dev boards retain their full keepout');
console.log('Wire routing: pin escapes, obstacle clearance, maze, ties, cache and blocked paths passed.');
