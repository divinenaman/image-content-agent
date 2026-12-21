import { test } from "node:test";
import assert from "node:assert/strict";
import { clock, sinceSeconds } from "../src/lib/elapsed.js";

test("the clock reads minutes and seconds", () => {
  assert.equal(clock(0), "0:00");
  assert.equal(clock(65.9), "1:05");
  assert.equal(clock(-3), "0:00");
});

test("elapsed time counts from a unix timestamp in seconds", () => {
  assert.equal(sinceSeconds(100, 160_000), 60);
});

test("no start time means no clock", () => {
  assert.equal(sinceSeconds(undefined, 160_000), null);
  assert.equal(sinceSeconds(0, 160_000), null);
});
