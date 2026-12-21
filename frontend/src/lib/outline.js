// Sticker outline for image layers: the same square dilation of the art's
// alpha that the backend draws (layout/canvas.py outline_under), so the editor
// matches the composite and the preview.

const MAX_WIDTH = 16; // px, as backend OUTLINE_MAX_WIDTH

/** A valid style.outline as {color, width}, else null. */
export function outlineSpec(outline) {
  if (!outline || typeof outline !== "object") return null;
  const color = String(outline.color || "").trim();
  const width = Math.round(Number(outline.width) || 0);
  if (!/^#?[0-9a-fA-F]{6}$/.test(color) || width < 1) return null;
  return { color: color.startsWith("#") ? color : `#${color}`, width: Math.min(width, MAX_WIDTH) };
}

/** Offsets whose union of shifted copies equals a square dilation by `width`. */
export function dilationOffsets(width) {
  const step = Math.max(1, Math.round(width / 4));
  const out = [];
  for (let dy = -width; dy <= width; dy += step) {
    for (let dx = -width; dx <= width; dx += step) out.push([dx, dy]);
  }
  // the exact edge of the square, so the outline reaches its full width
  for (let k = -width; k <= width; k += 1) out.push([k, -width], [k, width], [-width, k], [width, k]);
  return out;
}

/** An offscreen canvas holding the outline silhouette, `width` px larger on every side. */
export function outlineCanvas(img, w, h, spec) {
  const pad = spec.width;
  const c = document.createElement("canvas");
  c.width = Math.ceil(w + 2 * pad);
  c.height = Math.ceil(h + 2 * pad);
  const ctx = c.getContext("2d");
  for (const [dx, dy] of dilationOffsets(pad)) ctx.drawImage(img, pad + dx, pad + dy, w, h);
  ctx.globalCompositeOperation = "source-in";
  ctx.fillStyle = spec.color;
  ctx.fillRect(0, 0, c.width, c.height);
  return c;
}
