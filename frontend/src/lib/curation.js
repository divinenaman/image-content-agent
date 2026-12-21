/** The director's shortlist and gaps on a proposal, and chat pins. */

const GAP_BADGES = {
  found: { label: "found in library", tone: "found" },
  paint: { label: "painted in scene", tone: "paint" },
  ask: { label: "asked you", tone: "ask" },
};

/** Badge for a gap's resolution; unknown resolutions read as open. */
export function gapBadge(resolution) {
  return GAP_BADGES[resolution] || { label: "open", tone: "open" };
}

/** The shortlist with safe defaults: { elements: [], references: [] }. */
export function shortlistOf(m) {
  const s = m?.shortlist || {};
  return {
    elements: Array.isArray(s.elements) ? s.elements.filter((e) => e && e.id) : [],
    references: Array.isArray(s.references) ? s.references.filter((r) => r && r.id) : [],
  };
}

/** True when a proposal has anything for the "What I'll use" section. */
export function hasCuration(m) {
  const s = shortlistOf(m);
  return s.elements.length + s.references.length + (Array.isArray(m?.gaps) ? m.gaps.length : 0) > 0;
}

/** Ids of pinned assets as a Set. */
export function pinnedIds(pins) {
  return new Set((Array.isArray(pins) ? pins : []).map((p) => p?.id).filter(Boolean));
}

/** Assets shown by a find_assets step, as [{ id, name, path }]: from
 *  m.assets, or from images that carry an asset_id. */
export function assetResults(m) {
  const out = [];
  const seen = new Set();
  const add = (id, name, path) => {
    if (!id || seen.has(id)) return;
    seen.add(id);
    out.push({ id, name: name || id, path: path || "" });
  };
  (Array.isArray(m?.assets) ? m.assets : []).forEach((a) => add(a?.id || a?.asset_id, a?.name, a?.png || a?.path));
  (Array.isArray(m?.images) ? m.images : []).forEach((im) => add(im?.asset_id, im?.caption, im?.path));
  return out;
}
