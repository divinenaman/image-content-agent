import { test } from "node:test";
import assert from "node:assert/strict";
import { expressivenessLine } from "../src/lib/expressiveness.js";

test("the director's level and reason in one short line", () => {
  assert.equal(expressivenessLine({ level: 4, why: "launch pushes a calm brand up" }),
    "Expressiveness 4/5 — launch pushes a calm brand up");
});

test("a level without a reason, and nothing without a level", () => {
  assert.equal(expressivenessLine({ level: 2 }), "Expressiveness 2/5");
  assert.equal(expressivenessLine(null), "");
  assert.equal(expressivenessLine({ level: "x" }), "");
});

test("out-of-range levels are clamped", () => {
  assert.equal(expressivenessLine({ level: 9, why: "" }), "Expressiveness 5/5");
});
