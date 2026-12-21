// Pure text-style helpers shared by the canvas editor (and its tests).

/** The family name a font file is registered under: its file stem. */
export function fontStem(src) {
  return String(src || "").split("/").pop().replace(/\.[^.]+$/, "");
}

/** CSS font-family for a run or a plain text style: the registered file
 *  family first, then the display name, then the given fallback. */
export function fontFamily(s = {}, fallback = "sans-serif") {
  const file = fontStem(s.font_src);
  return `${file || s.font || "Figtree"}, ${s.font || fallback}, ${fallback}`;
}

const sameText = (a, b) => String(a).toUpperCase() === String(b).toUpperCase();

/** New words for a text layer. Display runs carry measured x/w, so they are
 *  kept only while every line still reads the same (case aside); any real
 *  change falls back to plain text, carrying the first run's font and colour. */
export function editedStyle(style = {}, content = "") {
  const out = { ...style, lines: undefined };
  if (!style.runs?.length) return out;
  const lines = String(content).split("\n");
  const unchanged = lines.length === style.runs.length && style.runs.every((r, i) => sameText(r.text, lines[i]));
  if (unchanged) {
    const upper = (r) => style.case === "upper" || r.text === r.text.toUpperCase();
    return { ...out, runs: style.runs.map((r, i) => ({ ...r, text: upper(r) ? lines[i].toUpperCase() : lines[i] })) };
  }
  const first = style.runs[0];
  return {
    ...out,
    runs: undefined,
    font: style.font || first.font,
    font_src: style.font_src || first.font_src,
    weight: style.weight || first.weight,
    color: style.color || first.color,
  };
}
