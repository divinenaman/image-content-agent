import { test } from "node:test";
import assert from "node:assert/strict";
import { editedStyle, fontFamily, fontStem } from "../src/lib/textStyle.js";

const style = {
  lines: ["OLD"],
  runs: [
    { text: "SUMMER", x: 10, w: 300, size: 80, font: "Anton", font_src: "/fonts/anton.ttf", color: "#fff", weight: 700 },
    { text: "Sale", x: 40, w: 120, size: 40, font: "Anton", font_src: "/fonts/anton.ttf" },
  ],
};

test("same words keep display runs (and their case)", () => {
  const out = editedStyle(style, "summer\nSale");
  assert.equal(out.runs.length, 2);
  assert.equal(out.runs[0].text, "SUMMER");
  assert.equal(out.runs[0].x, 10);
  assert.equal(out.lines, undefined);
});

test("changed words drop stale runs and fall back to plain text with the run's font", () => {
  const out = editedStyle(style, "WINTER\nSale");
  assert.equal(out.runs, undefined);
  assert.equal(out.font, "Anton");
  assert.equal(out.font_src, "/fonts/anton.ttf");
  assert.equal(out.color, "#fff");
});

test("a different line count falls back to plain text", () => {
  assert.equal(editedStyle(style, "SUMMER").runs, undefined);
});

test("plain styles pass through without lines", () => {
  assert.deepEqual(editedStyle({ font: "Inter", lines: ["a"] }, "b"), { font: "Inter", lines: undefined });
});

test("font family resolves the registered file stem first", () => {
  assert.equal(fontStem("/a/b/Nunito-Bold.ttf"), "Nunito-Bold");
  assert.equal(fontFamily({ font: "Nunito", font_src: "/f/nunito.ttf" }), "nunito, Nunito, sans-serif");
  assert.equal(fontFamily({}), "Figtree, sans-serif, sans-serif");
});
