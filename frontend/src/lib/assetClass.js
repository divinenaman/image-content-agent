/** Element / reference helpers for the brand library. */

export const CLASS_TABS = [
  ["all", "All"],
  ["element", "Elements"],
  ["reference", "References"],
];

/** The asset's class; assets indexed before classes existed are elements. */
export function classOf(asset) {
  return asset?.cls === "reference" ? "reference" : "element";
}

/** The other class: what the Element ⇄ Reference toggle switches to. */
export function otherClass(cls) {
  return cls === "reference" ? "element" : "reference";
}

/** Assets shown under a tab ("all" | "element" | "reference"). */
export function filterByClass(assets, tab) {
  const list = Array.isArray(assets) ? assets : [];
  if (tab !== "element" && tab !== "reference") return list;
  return list.filter((a) => classOf(a) === tab);
}

/** How many assets sit under each tab: { all, element, reference }. */
export function classCounts(assets) {
  const list = Array.isArray(assets) ? assets : [];
  const reference = list.filter((a) => classOf(a) === "reference").length;
  return { all: list.length, element: list.length - reference, reference };
}

/** True when the user chose the class themselves (re-ingest keeps it). */
export function isUserLocked(asset) {
  return asset?.role_lock === "user";
}

const CARD_FIELDS = [
  ["device", "device"],
  ["layout", "layout"],
  ["typography", "type"],
  ["colour", "colour"],
  ["picture", "picture"],
  ["mood", "mood"],
];

/** A reference's style card as labelled lines; [] when it has none. */
export function styleCardLines(card) {
  if (!card || typeof card !== "object") return [];
  const lines = CARD_FIELDS.filter(([key]) => typeof card[key] === "string" && card[key].trim()).map(
    ([key, label]) => `${label}: ${card[key].trim()}`
  );
  const tags = Array.isArray(card.tags) ? card.tags.filter((t) => typeof t === "string" && t.trim()) : [];
  if (tags.length) lines.push(`tags: ${tags.join(", ")}`);
  return lines;
}

/** The short device / mood summary shown on a reference tile. */
export function styleCardSummary(card) {
  if (!card || typeof card !== "object") return "";
  return ["device", "mood"]
    .map((k) => (typeof card[k] === "string" ? card[k].trim() : ""))
    .filter(Boolean)
    .join(" · ");
}
