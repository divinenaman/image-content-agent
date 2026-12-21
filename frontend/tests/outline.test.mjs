import test from "node:test";
import assert from "node:assert/strict";
import { outlineSpec, dilationOffsets } from "../src/lib/outline.js";

test("a valid outline is normalised and capped like the backend", () => {
  assert.deepEqual(outlineSpec({ color: "ffffff", width: 40 }), { color: "#ffffff", width: 16 });
});

test("a malformed outline is ignored", () => {
  assert.equal(outlineSpec({ color: "white", width: 3 }), null);
  assert.equal(outlineSpec({ color: "#000000", width: 0 }), null);
  assert.equal(outlineSpec(null), null);
});

test("dilation offsets reach every corner of the square at full width", () => {
  const offs = dilationOffsets(6).map(([x, y]) => `${x},${y}`);
  for (const c of ["-6,-6", "6,-6", "-6,6", "6,6", "0,0"]) assert.ok(offs.includes(c), c);
  assert.ok(dilationOffsets(6).every(([x, y]) => Math.abs(x) <= 6 && Math.abs(y) <= 6));
});
