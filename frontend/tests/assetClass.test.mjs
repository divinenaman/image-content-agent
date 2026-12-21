import { test } from "node:test";
import assert from "node:assert/strict";
import { classCounts, classOf, filterByClass, isUserLocked, otherClass, styleCardLines, styleCardSummary } from "../src/lib/assetClass.js";

const assets = [
  { id: "a", cls: "element" },
  { id: "b", cls: "reference" },
  { id: "c" }, // indexed before classes existed
];

test("tabs filter by class, untagged assets count as elements", () => {
  assert.deepEqual(filterByClass(assets, "all").map((a) => a.id), ["a", "b", "c"]);
  assert.deepEqual(filterByClass(assets, "element").map((a) => a.id), ["a", "c"]);
  assert.deepEqual(filterByClass(assets, "reference").map((a) => a.id), ["b"]);
  assert.deepEqual(filterByClass(null, "reference"), []);
});

test("counts per tab", () => {
  assert.deepEqual(classCounts(assets), { all: 3, element: 2, reference: 1 });
});

test("toggle flips the class", () => {
  assert.equal(otherClass("element"), "reference");
  assert.equal(otherClass("reference"), "element");
  assert.equal(classOf({}), "element");
});

test("only a user choice is locked", () => {
  assert.equal(isUserLocked({ role_lock: "user" }), true);
  assert.equal(isUserLocked({ role_lock: "auto" }), false);
  assert.equal(isUserLocked({}), false);
});

test("style card reads as labelled lines and a device / mood summary", () => {
  const card = { device: "split diagonal", mood: "playful", layout: "", tags: ["bold", " "], colour: "duotone" };
  assert.deepEqual(styleCardLines(card), ["device: split diagonal", "colour: duotone", "mood: playful", "tags: bold"]);
  assert.equal(styleCardSummary(card), "split diagonal · playful");
  assert.deepEqual(styleCardLines({}), []);
  assert.equal(styleCardSummary(null), "");
});
