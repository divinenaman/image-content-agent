// Layers that travel together in the editor: a filled shape and every text or
// image sitting (mostly) inside it — a CTA pill and its label, a stat card and
// its numeral, label and icon. Dragging any of them moves the group.

/** @param {number[]} a @param {number[]} b @returns {boolean} a lies mostly inside b */
export function inside(a, b, frac = 0.8) {
  const [ax, ay, aw, ah] = a;
  const [bx, by, bw, bh] = b;
  const ix = Math.max(0, Math.min(ax + aw, bx + bw) - Math.max(ax, bx));
  const iy = Math.max(0, Math.min(ay + ah, by + bh) - Math.max(ay, by));
  return ix * iy >= frac * aw * ah;
}

/** A filled shape can hold content; a stroke-only ring cannot. */
export function isHolder(l) {
  const fill = String(l?.style?.fill || "").toLowerCase();
  return l?.type === "shape" && !!fill && fill !== "none" && fill !== "transparent";
}

/** Indices of the layers bound to layer i (its holder and the holder's content). */
export function linkedLayers(i, layers) {
  const me = layers[i];
  if (!me?.bbox) return [];
  if (isHolder(me)) {
    return layers
      .map((l, j) => (j !== i && (l.type === "text" || l.type === "image") && l.bbox && inside(l.bbox, me.bbox) ? j : -1))
      .filter((j) => j >= 0);
  }
  const holder = layers.findIndex((l, j) => j !== i && isHolder(l) && l.bbox && inside(me.bbox, l.bbox));
  return holder >= 0 ? [holder, ...linkedLayers(holder, layers).filter((j) => j !== i)] : [];
}
