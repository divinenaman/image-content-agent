/** Question cards: the agent asks, the user answers once. */

/** True while the question still takes an answer. */
export function isOpen(q) {
  return q?.status !== "answered";
}

/** The answer to send: trimmed text, or "" when there is nothing to send. */
export function answerToSend(value) {
  return typeof value === "string" ? value.trim() : "";
}

/** Options as a clean list of non-empty strings. */
export function questionOptions(q) {
  return (Array.isArray(q?.options) ? q.options : []).filter((o) => typeof o === "string" && o.trim());
}
