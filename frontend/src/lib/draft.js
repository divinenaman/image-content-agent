/** The variant a draft belongs to: the manifest names it; otherwise follow the
 *  draft's parents back to a variant draft (job_x_v2 -> draft "v2"). */
export function variantForDraft(job, draft, manifest) {
  const variants = job?.variants || [];
  const byId = (id) => variants.find((v) => v.id === id);
  if (manifest?.variant_id && byId(manifest.variant_id)) return manifest.variant_id;
  const edits = job?.edits || [];
  const seen = new Set();
  let d = draft;
  while (d && !seen.has(d)) {
    seen.add(d);
    const id = d;
    const v = variants.find((x) => String(x.id).split("_").pop() === id);
    if (v) return v.id;
    d = edits.find((e) => e.id === id)?.parent || "";
  }
  return job?.selected || variants[0]?.id || "";
}
