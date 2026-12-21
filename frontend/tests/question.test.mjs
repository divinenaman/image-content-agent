import { test } from "node:test";
import assert from "node:assert/strict";
import { answerToSend, isOpen, questionOptions } from "../src/lib/question.js";

test("open until answered", () => {
  assert.equal(isOpen({ status: "open" }), true);
  assert.equal(isOpen({}), true);
  assert.equal(isOpen({ status: "answered" }), false);
});

test("answers are trimmed; blanks send nothing", () => {
  assert.equal(answerToSend("  yes "), "yes");
  assert.equal(answerToSend("   "), "");
  assert.equal(answerToSend(undefined), "");
});

test("options drop blanks and non-strings", () => {
  assert.deepEqual(questionOptions({ options: ["A", "", 3, " B "] }), ["A", " B "]);
  assert.deepEqual(questionOptions({}), []);
});
