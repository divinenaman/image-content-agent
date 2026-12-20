/** Variant cards of one job fold into a run cell (with its concepts); other
 *  consecutive cards of the same step read as one card. */
export function groupSteps(messages) {
  const out = [];
  messages.forEach((m) => {
    const prev = out[out.length - 1];
    if (m.kind === "proposal") {  // each proposal is its own card
      out.push(m);
      return;
    }
    if (m.variant) {
      if (prev?.role === "run" && prev.job_id === m.job_id) {
        out[out.length - 1] = { ...prev, variants: [...prev.variants, m] };
      } else {
        const concepts = prev?.step === "Concepts planned" && prev.job_id === m.job_id ? out.pop() : null;
        out.push({ id: `run-${m.id}`, role: "run", job_id: m.job_id, variants: [m], notes: concepts?.notes || [] });
      }
      return;
    }
    if (m.role === "step" && prev?.role === "step" && prev.step === m.step && !m.editor && !prev.editor) {
      out[out.length - 1] = {
        ...prev,
        text: [prev.text, m.text].filter(Boolean).join("\n"),
        images: [...(prev.images || []), ...(m.images || [])],
        assets: [...(prev.assets || []), ...(m.assets || [])],
        notes: [...(prev.notes || []), ...(m.notes || [])],
      };
      return;
    }
    out.push(m);
  });
  return out;
}
