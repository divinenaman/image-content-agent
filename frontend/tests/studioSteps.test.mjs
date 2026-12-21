import { test } from "node:test";
import assert from "node:assert/strict";
import { studioSteps, studioReference } from "../src/lib/studioSteps.js";

const dir = "/ws/brands/b/jobs/j";
const layoutFirst = {
  id: "j_v1",
  trajectory: "layout",
  image: `${dir}/j_v1_design.png`,
  ref_image: `${dir}/j_v1_bg_guide.png`,
  layout_image: `${dir}/j_v1_layout.png`,
  history: [`${dir}/j_v1_bg.png`],
};
const bgFirst = {
  id: "j_v2",
  trajectory: "bg",
  image: `${dir}/j_v2_design.png`,
  ref_image: "",
  layout_image: `${dir}/j_v2_layout.png`,
  history: [`${dir}/j_v2_bg.png`],
};

test("layout-first: layout, then the reference sent, then the painting, then the design", () => {
  const s = studioSteps(layoutFirst);
  assert.deepEqual(s.map((x) => x.key), ["layout", "reference", "background", "design"]);
  assert.equal(s[1].src, layoutFirst.ref_image);
  assert.equal(s[2].src, layoutFirst.history[0]);
  assert.equal(s.at(-1).src, layoutFirst.image);
});

test("background-first: the painting comes first, then the pieces placed on it, then the design", () => {
  const s = studioSteps(bgFirst);
  assert.deepEqual(s.map((x) => x.key), ["background", "layout", "design"]);
  assert.ok(s.every((x) => x.src));
});

test("only the wireframe is transparent: every other step is an opaque image", () => {
  for (const v of [layoutFirst, bgFirst]) {
    for (const st of studioSteps(v)) assert.equal(st.transparent, st.key === "layout", `${v.id} ${st.key}`);
  }
});

test("older jobs that stored the reference as the layout get the wireframe from the design's folder", () => {
  const old = { ...layoutFirst, layout_image: layoutFirst.ref_image };
  const lay = studioSteps(old).find((x) => x.key === "layout");
  assert.equal(lay.src, `${dir}/j_v1_layout.png`);
  const noLayout = { ...bgFirst, layout_image: "" };
  assert.equal(studioSteps(noLayout).find((x) => x.key === "layout").src, `${dir}/j_v2_layout.png`);
});

test("a failed painting says so, and steps without a file are left out", () => {
  const s = studioSteps({ ...layoutFirst, fill_error: "quota", history: [] });
  assert.ok(!s.some((x) => x.key === "background"));
  assert.match(s.find((x) => x.key === "design").label, /fallback/i);
});

test("the reference panel tells the truth per trajectory", () => {
  assert.match(studioReference(layoutFirst).caption, /art and logo/i);
  assert.doesNotMatch(studioReference(layoutFirst).caption, /text/i);
  assert.equal(studioReference(bgFirst).src, "");
  assert.match(studioReference(bgFirst).caption, /no reference/i);
});
