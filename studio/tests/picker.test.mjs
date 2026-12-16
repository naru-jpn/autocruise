import { test } from "node:test";
import assert from "node:assert/strict";
import { bounds, geometry, indexElements, matches, pointAt, relativePoint, pointSelection, zoomStep } from "../src/app/hitTest.ts";

const device = { screen_width: 393, screen_height: 852 };
const full = { x: 0, y: 0, width: 393, height: 852 };
const small = { x: 90, y: 170, width: 120, height: 30 };
const cell = { index: 0, role: "cell", frame: full, id: "row" };
const button = { index: 5, role: "tap", frame: { ...small, height: 48 }, id: "profile", parent_index: 0 };
const label = { index: 7, role: "text", text: "Profile settings", frame: small, parent_index: 5 };
const elements = [label, cell, button];

test("fractional fit, native rounding, zoom and scroll preserve the picked device point", () => {
  for (const pixels of [[393,852], [1178,2556]]) {
    const size = geometry(device, pixels);
    for (const factor of [.2,.39,.61,1,2,8]) {
      const rect = { left: -87.2, top: 33.3, width: pixels[0]*factor, height: pixels[1]*factor };
      const b = bounds(small, size);
      const hit = pointAt(rect.left + (b.left+b.width/2)*rect.width, rect.top+(b.top+b.height/2)*rect.height, rect, size);
      assert.ok(Math.abs(hit.x-150)<1e-8 && Math.abs(hit.y-185)<1e-8);
    }
  }
});

test("letterboxing, invalid dimensions and rotated frames cannot fabricate hits", () => {
  assert.equal(geometry(device, [852,393]), undefined);
  assert.equal(geometry({ ...device, screen_width: 0 }, [393,852]), undefined);
  const rect = { left: 100, top: 5, width: 200, height: 400 };
  for (const [x,y] of [[99,90],[300,90],[150,4],[150,405]])
    assert.equal(pointAt(x,y,rect,full),undefined);
  assert.deepEqual(pointAt(100,5,rect,full),{x:0,y:0});
  assert.equal(bounds(undefined,full),undefined);
  assert.equal(bounds({ ...small, x: 900 },full),undefined);
  assert.equal(bounds({ ...small, height: 0 },full),undefined);
  assert.deepEqual(bounds({ x: -50, y: 75, width: 80, height: 40 },{width:100,height:100}),
    {left:0,top:.75,width:.3,height:.25});
});

test("overlapping controls precede labels, and index zero remains a valid parent", () => {
  const { hits, parents } = indexElements(elements);
  assert.deepEqual(hits({x:90,y:170}),[button,label,cell]);
  assert.deepEqual(hits({x:210,y:200}),[cell]);
  assert.deepEqual(parents(label),[cell,button]);
  assert.equal(elements[0],label);
});

test("missing and cyclic parent links never imply a hierarchy from geometry", () => {
  const orphan = { ...label, parent_index: 42 };
  assert.deepEqual(indexElements([cell,orphan]).parents(orphan),[]);
  const cycle = { ...cell, parent_index: 5 };
  assert.deepEqual(indexElements([cycle,button]).parents(button),[cycle]);
});

test("disabled controls, duplicate ids and missing frames remain distinguishable", () => {
  const disabled = { ...button, disabled:true, id:"row" };
  const noFrame = { index: 9, id:"open",role:"tap",selector:"SettingsButton" };
  const items = indexElements([cell,noFrame,disabled,label]);
  assert.deepEqual(items.hits({x:95,y:180}),[label,disabled,cell]);
  assert.ok(matches(noFrame,"settingsbutton"));
  assert.ok(matches(button," PROFILE "));
  assert.ok(matches(button,"tap"));
  assert.ok(matches(label,"SETTINGS"));
  assert.ok(!matches(label,"other"));
});

test("zoom clamps even at extreme sizes and round trips between steps", () => {
  assert.equal(zoomStep(8,1),8);
  assert.equal(zoomStep(.05,-1),.05);
  assert.equal(zoomStep(zoomStep(1,1),-1),1);
});

test("locator IDs never break hover ties or resolve overlapping elements", () => {
  const a = {...button, index: 0, id: ""};
  const b = {...button, index: 1, id: "unique"};
  assert.deepEqual(indexElements([b, a]).hits({ x: 90, y: 170 }), [a, b]);
});

test("an explicit choice is required even for a single ambiguous candidate", () => {
  const point = { x: 1, y: 2 };
  for (const status of ["ambiguous", "unmatched", "stale"]) {
    const choice = pointSelection("snapshot", point, { status, candidates: [0] });
    assert.equal(choice.index, undefined);
    assert.equal(choice.snapshot, "snapshot");
    assert.equal(choice.point, point);
  }
  assert.equal(pointSelection("snapshot", point, { status: "resolved", candidates: [0] }).index, 0);
});

test("relative tap uses the full frame and requires an actual pick", () => {
  const frame = { x: -10, y: 248, width: 100, height: 44 };
  assert.deepEqual(relativePoint(frame, { x: 0, y: 270 }), { x: 0.1, y: 0.5 });
  assert.equal(relativePoint(frame), undefined);
  assert.equal(relativePoint(frame, { x: 90, y: 270 }), undefined);
  assert.equal(relativePoint({ ...frame, width: 0 }, { x: 0, y: 270 }), undefined);
});
