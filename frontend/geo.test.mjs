import test from "node:test";
import assert from "node:assert/strict";
import { distanceKm, hasPoint, placeLabels, viewport } from "./src/geo.ts";

const a={latitude:31.23,longitude:121.47};
const b={latitude:31.31,longitude:121.58};

test("地图忽略空值、非法数值和经纬度颠倒的三城门店",()=>{
  for(const p of [{},{latitude:null,longitude:1},{latitude:121.47,longitude:31.23},{...a,longitude:NaN}])
    assert.equal(hasPoint(p),false);
  assert.equal(hasPoint(a),true);
});
test("球面直线距离对称，同址为零",()=>{
  assert.equal(distanceKm(a,a),0);
  assert.equal(distanceKm(a,b),distanceKm(b,a));
  assert.ok(Math.abs(distanceKm(a,{...a,latitude:a.latitude+1})-111.195)<0.01);
});
test("全图容纳所有点，放大时选中门店居中，只请求视区内的瓦片",()=>{
  for(const points of [[a],[a,a],[a,b]]) {
    const v=viewport(points,580,240,0,0);
    for(const m of v.marks) assert.ok(m.left>=39 && m.left<=541 && m.top>=39 && m.top<=201);
    for(const t of v.tiles) assert.ok(t.left<580 && t.top<240 && t.left>-256 && t.top>-256);
    assert.ok(v.bar>0 && v.bar<=90);
  }
  const v=viewport([a,b],580,240,1,2);
  assert.deepEqual(v.marks[1],{left:290,top:120});
  assert.ok(v.marks[1].top<v.marks[0].top && v.marks[1].left>v.marks[0].left);
});

test("同址六家编号不重叠，原位置保持不变",()=>{
  const marks=Array.from({length:6},()=>({left:40,top:40}));
  const labels=placeLabels(marks,300,240);
  for(const [i,p] of labels.entries()) {
    assert.ok(p && p.left>=18 && p.top>=18);
    for(const q of labels.slice(i+1)) assert.ok(Math.hypot(q.left-p.left,q.top-p.top)>=37);
    assert.deepEqual(marks[i],{left:40,top:40});
  }
});
