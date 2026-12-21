import { test } from "node:test";
import assert from "node:assert/strict";
import { awaitingReply } from "../src/lib/chatThinking.js";

test("a user question waits for the reply", () => {
  assert.equal(awaitingReply([{ role: "user", text: "make an ad" }]), true);
});

test("a dropped reference is a note: no reply is awaited", () => {
  assert.equal(awaitingReply([{ role: "user", text: "Style reference…", note: true }]), false);
});

test("an answered chat and an empty chat wait for nothing", () => {
  assert.equal(awaitingReply([{ role: "user" }, { role: "assistant" }]), false);
  assert.equal(awaitingReply([]), false);
});
