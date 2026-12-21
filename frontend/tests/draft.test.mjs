import { test } from "node:test";
import assert from "node:assert/strict";
import { variantForDraft } from "../src/lib/draft.js";

const job = {
  selected: "job_a_v1",
  variants: [{ id: "job_a_v1" }, { id: "job_a_v2" }],
  edits: [
    { id: "v2", parent: "" },
    { id: "e1", parent: "v2" },
    { id: "e2", parent: "e1" },
  ],
};

test("manifest variant_id wins", () => {
  assert.equal(variantForDraft(job, "e2", { variant_id: "job_a_v2" }), "job_a_v2");
});

test("variant draft id maps to its variant, not the winner", () => {
  assert.equal(variantForDraft(job, "v2", null), "job_a_v2");
});

test("edit drafts follow parents to their variant", () => {
  assert.equal(variantForDraft(job, "e2", {}), "job_a_v2");
});

test("unknown drafts fall back to the selected variant", () => {
  assert.equal(variantForDraft(job, "generated", {}), "job_a_v1");
});
