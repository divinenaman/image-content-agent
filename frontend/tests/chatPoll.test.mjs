import { test } from "node:test";
import assert from "node:assert/strict";
import { chatSignature } from "../src/lib/chatPoll.js";

const base = { total: 1, context: {}, messages: [{ id: "m1", draft: "v1", status: "ready", images: [], wait: "" }] };
const patched = (patch) => ({ ...base, messages: [{ ...base.messages[0], ...patch }] });

test("identical payloads share a signature", () => {
  assert.equal(chatSignature(base), chatSignature(structuredClone(base)));
});

for (const [name, patch] of [
  ["images", { images: [{ path: "a.png" }] }],
  ["text", { text: "new" }],
  ["plan", { plan: { image_plan: "x" } }],
  ["wait", { wait: "judging" }],
]) {
  test(`a ${name} patch on an existing message changes the signature`, () => {
    assert.notEqual(chatSignature(base), chatSignature(patched(patch)));
  });
}
