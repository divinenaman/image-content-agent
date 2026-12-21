import { test } from "node:test";
import assert from "node:assert/strict";
import { groupSteps } from "../src/lib/groupSteps.js";

test("variant cards of one job fold into a run with its concepts", () => {
  const out = groupSteps([
    { id: "c", role: "step", step: "Concepts planned", job_id: "j", notes: ["a"] },
    { id: "1", role: "step", variant: "v1", job_id: "j" },
    { id: "2", role: "step", variant: "v2", job_id: "j" },
  ]);
  assert.equal(out.length, 1);
  assert.equal(out[0].role, "run");
  assert.equal(out[0].id, "run-1");
  assert.deepEqual(out[0].notes, ["a"]);
  assert.equal(out[0].variants.length, 2);
});

test("consecutive cards of the same step merge; proposals stay apart", () => {
  const out = groupSteps([
    { id: "a", role: "step", step: "Ingest", text: "x", images: [{ path: "1" }] },
    { id: "b", role: "step", step: "Ingest", text: "y", images: [{ path: "2" }] },
    { id: "p", kind: "proposal" },
    { id: "q", kind: "proposal" },
  ]);
  assert.equal(out.length, 3);
  assert.equal(out[0].text, "x\ny");
  assert.equal(out[0].images.length, 2);
});

test("consecutive asset steps merge their asset lists", () => {
  const out = groupSteps([
    { id: "1", role: "step", step: "Brand assets", assets: [{ id: "a" }] },
    { id: "2", role: "step", step: "Brand assets", assets: [{ id: "b" }] },
  ]);
  assert.equal(out.length, 1);
  assert.deepEqual(out[0].assets.map((a) => a.id), ["a", "b"]);
});
