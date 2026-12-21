import { test } from "node:test";
import assert from "node:assert/strict";
import { assetResults, gapBadge, hasCuration, pinnedIds, shortlistOf } from "../src/lib/curation.js";

test("gap badges name each resolution", () => {
  assert.equal(gapBadge("found").label, "found in library");
  assert.equal(gapBadge("paint").label, "painted in scene");
  assert.equal(gapBadge("ask").label, "asked you");
  assert.deepEqual(gapBadge("??"), { label: "open", tone: "open" });
});

test("shortlist defaults and drops entries without ids", () => {
  assert.deepEqual(shortlistOf({}), { elements: [], references: [] });
  const s = shortlistOf({ shortlist: { elements: [{ id: "a" }, { name: "x" }], references: [{ id: "r" }] } });
  assert.deepEqual(s.elements.map((e) => e.id), ["a"]);
  assert.deepEqual(s.references.map((e) => e.id), ["r"]);
});

test("curation shows only when there is something to show", () => {
  assert.equal(hasCuration({}), false);
  assert.equal(hasCuration({ gaps: [{ need: "logo", resolution: "ask" }] }), true);
  assert.equal(hasCuration({ shortlist: { references: [{ id: "r" }] } }), true);
});

test("pinned ids", () => {
  assert.deepEqual([...pinnedIds([{ id: "a" }, { id: "b" }, null])], ["a", "b"]);
  assert.equal(pinnedIds(undefined).size, 0);
});

test("asset results come from m.assets or images with asset ids, deduped", () => {
  const m = {
    assets: [{ id: "a", name: "Owl", png: "w/a.png" }],
    images: [{ asset_id: "a", path: "w/a.png", caption: "Owl" }, { asset_id: "b", path: "w/b.png", caption: "Logo" }, { path: "c.png" }],
  };
  assert.deepEqual(assetResults(m), [
    { id: "a", name: "Owl", path: "w/a.png" },
    { id: "b", name: "Logo", path: "w/b.png" },
  ]);
  assert.deepEqual(assetResults({ images: [{ path: "x.png" }] }), []);
});
