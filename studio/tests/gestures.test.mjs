import { test } from "node:test";
import assert from "node:assert/strict";
import { fit, position, press, wheelBuffer } from "../src/app/gestures.ts";

const box = { left: 100, top: 80, width: 300, height: 600 };
const start = { x: 0.5, y: 0.5 };

test("map object-fit video in either orientation, excluding bars and far edges", () => {
  const r = fit({ ...box, left: 0, width: 500 }, {width:780, height:1560});
  assert.deepEqual(r, box);
  assert.equal(position({clientX: 99, clientY: 380},r), undefined);
  assert.equal(position({clientX: 400, clientY: 380},r), undefined);
  assert.deepEqual(position({clientX: 250, clientY: 380},r), start);
  assert.deepEqual(fit(box, {width:1600,height:800}), {...box,top:305,height:150});
});

test("small drift preserves the intended point, held or canceled presses never tap", () => {
  assert.deepEqual(press(box,start,10).finish({x:0.51,y:0.5},210),{kind:"tap",start});
  assert.equal(press(box,start,10).finish(start,900),undefined);
  const p = press(box,start,10);
  p.move({x:0.6,y:0.5});
  assert.equal(p.finish(start,100),undefined);
  const outside = press(box,start,10);
  outside.move(undefined);
  assert.equal(outside.finish({x:0.7,y:0.6},110),undefined);
});

test("horizontal, vertical and diagonal swipes retain timing and direction", () => {
  for (const end of [{x:0.9,y:0.5},{x:0.5,y:0.3},{x:0.1,y:0.6}])
    assert.deepEqual(press(box,start,10).finish(end,260), {kind:"swipe",start,end,duration:250});
});

test("wheel movement is bounded, anchored, reversible and expires", () => {
  const w = wheelBuffer();
  for(let i=0;i<50;i++)w.push(start,0,80,0,box,i);
  const g=w.take(55);
  assert.equal(g.kind,"wheel");
  assert.ok(Math.abs(g.end.y-0.18)<1e-6);
  assert.equal(w.take(55),undefined);
  w.push(start,0,100,0,box,80);
  w.push(start,0,-3,1,box,90);
  assert.equal(w.take(100).end.y,0.58);
  w.push(start,1,0,2,box,130);
  assert.equal(w.take(450),undefined);
  w.push({x:0.002,y:0.5},100,0,0,box,500);
  assert.equal(w.take(515),undefined);
  w.push(start,-30,0,0,box,600);
  w.clear();
  assert.equal(w.take(610),undefined);
});
