/** The plan card's one-line expressiveness note: "Expressiveness n/5 — why". */
export function expressivenessLine(e) {
  const n = Number(e?.level);
  if (!e || !Number.isFinite(n)) return "";
  const level = Math.max(1, Math.min(5, Math.round(n)));
  const why = String(e.why || "").trim();
  return why ? `Expressiveness ${level}/5 — ${why}` : `Expressiveness ${level}/5`;
}
