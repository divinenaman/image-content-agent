// node frontend/src/lib/layers.test.mjs
import assert from "node:assert/strict";
import { linkedLayers } from "../src/lib/layers.js";

const layers = [
  { type: "raster", role: "background", bbox: [0, 0, 1024, 1024] },
  { type: "shape", role: "cta_pill", bbox: [60, 500, 430, 80], style: { fill: "#58CC02" } },
  { type: "text", role: "cta", bbox: [90, 515, 360, 50] },
  { type: "text", role: "headline", bbox: [60, 120, 520, 140] },
  { type: "shape", role: "accent_ring", bbox: [40, 100, 600, 200], style: { fill: "none", stroke: "#FFC800" } },
];

assert.deepEqual(linkedLayers(2, layers), [1], "dragging the CTA label drags its pill");
assert.deepEqual(linkedLayers(1, layers), [2], "dragging the pill drags its label");
assert.deepEqual(linkedLayers(3, layers), [], "a stroke-only ring does not hold the headline");
console.log("layers ok");
