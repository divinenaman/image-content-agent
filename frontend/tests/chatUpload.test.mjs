import { test } from "node:test";
import assert from "node:assert/strict";
import { buildChatUploadForm, uploadSummary } from "../src/lib/chatUpload.js";

const file = (name) => new Blob(["x"], { type: "image/png" });

test("defaults: asset, saved", () => {
  const fd = buildChatUploadForm([file("a"), file("b")]);
  assert.equal(fd.getAll("files").length, 2);
  assert.equal(fd.get("use_as"), "asset");
  assert.equal(fd.get("save"), "true");
  assert.equal(fd.get("as_reference"), null);
});

test("reference, not saved", () => {
  const fd = buildChatUploadForm([file("a")], { useAs: "reference", save: false });
  assert.equal(fd.get("use_as"), "reference");
  assert.equal(fd.get("save"), "false");
});

test("an unknown choice falls back to asset", () => {
  assert.equal(buildChatUploadForm([], { useAs: "weird" }).get("use_as"), "asset");
});

test("summary says what happens", () => {
  assert.equal(uploadSummary(1, {}), "1 file as brand asset, saved to the brand library");
  assert.equal(uploadSummary(3, { useAs: "reference", save: false }), "3 files as style reference, this chat only");
});
