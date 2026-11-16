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
console.log('Wire routing: pin escapes, obstacle clearance, maze, ties, cache and blocked paths passed.');
