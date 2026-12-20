import { fileUrl } from "./lib/fileUrl";
import { buildChatUploadForm } from "./lib/chatUpload";

export { fileUrl };

const J = async (r) => {
  if (!r.ok) {
    // the server's own reason (FastAPI "detail") reads better than the status text
    const body = await r.json().catch(() => null);
    const detail = body && typeof body.detail === "string" ? body.detail : "";
    const err = new Error(detail || r.statusText || "request failed");
    err.status = r.status; // callers retry 404 "not ready" and tell 409 "busy" apart
    throw err;
  }
  return r.json();
};
const post = (url, body) =>
  fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) }).then(J);
const get = (url) => fetch(url).then(J);
const patch = (url, body) =>
  fetch(url, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) }).then(J);
const del = (url) => fetch(url, { method: "DELETE" }).then(J);

export const api = {
  health: () => get("/api/health"),
  brands: () => get("/api/brands"),
  createBrand: (id, name, typeset = "brand") => post("/api/brands", { id, name, typeset }),
  setBrandTypeset: (bid, typeset) =>
    fetch(`/api/brands/${bid}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ typeset }) }).then(J),
  typesets: () => get("/api/typesets"),
  brand: (bid) => get(`/api/brands/${bid}`),
  ingest: (bid, root) => post(`/api/brands/${bid}/ingest`, { root }),
  ingestStatus: (bid) => get(`/api/brands/${bid}/ingest_status`),
  upload: async (bid, files) => {
    const fd = new FormData();
    Array.from(files || []).forEach((f) => fd.append("files", f));
    const r = await fetch(`/api/brands/${bid}/upload`, { method: "POST", body: fd });
    return J(r);
  },
  tree: (bid) => get(`/api/brands/${bid}/tree`),
  assets: (bid, params = {}) => {
    const q = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== "" && v != null) q.set(k, v);
    });
    return get(`/api/brands/${bid}/assets?${q}`);
  },
  rules: (bid) => get(`/api/brands/${bid}/rules`),
  jobs: (bid) => get(`/api/brands/${bid}/jobs`),
  createJob: (bid, use_case, ratio, variants, folder) =>
    post(`/api/brands/${bid}/jobs`, { use_case, ratio, variants, folder }),
  job: (bid, jid) => get(`/api/brands/${bid}/jobs/${jid}`),
  manifest: (bid, jid, draft = "generated") => get(`/api/brands/${bid}/jobs/${jid}/manifest?draft=${encodeURIComponent(draft)}`),
  /** Save an edited manifest as a new draft; resolves to { draft: "<new id>" }. */
  saveManifest: (bid, jid, draft, manifest) =>
    fetch(`/api/brands/${bid}/jobs/${jid}/manifest?draft=${encodeURIComponent(draft)}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(manifest),
    }).then(J),
  createEdit: (bid, jid, parent, instruction) => post(`/api/brands/${bid}/jobs/${jid}/edits`, { parent, instruction }),
  autofix: (bid, jid, parent, chat_id = "") => post(`/api/brands/${bid}/jobs/${jid}/autofix`, { parent, chat_id }),
  edit: (bid, jid, eid) => get(`/api/brands/${bid}/jobs/${jid}/edits/${eid}`),
  refUrl: (bid, assetId) => `/api/brands/${bid}/refs/${assetId}`,
  chats: (bid) => get(`/api/brands/${bid}/chats`),
  newChat: (bid) => post(`/api/brands/${bid}/chats`),
  chat: (bid, cid, after = 0) => get(`/api/brands/${bid}/chats/${cid}?after=${after}`),
  chatSend: (bid, cid, text) => post(`/api/brands/${bid}/chats/${cid}/messages`, { text }),
  approveProposal: (bid, cid, mid, { brief, ratio, variants, typeset }) =>
    post(`/api/brands/${bid}/chats/${cid}/proposals/${mid}/approve`, { brief, ratio, variants, typeset }),
  generateFromPlan: (bid, cid, mid, edits) =>
    post(`/api/brands/${bid}/chats/${cid}/proposals/${mid}/generate`, { edits }),
  chatFocus: (bid, cid, job_id, draft) => post(`/api/brands/${bid}/chats/${cid}/focus`, { job_id, draft }),
  /** Upload in chat: useAs "asset" | "reference"; save puts it in the brand library. */
  chatUpload: async (bid, cid, files, { useAs = "asset", save = true } = {}) =>
    J(await fetch(`/api/brands/${bid}/chats/${cid}/upload`, { method: "POST", body: buildChatUploadForm(files, { useAs, save }) })),
  /** Switch an asset between element and reference; resolves to the updated asset. */
  setAssetClass: (bid, assetId, cls) => patch(`/api/brands/${bid}/assets/${encodeURIComponent(assetId)}`, { cls }),
  /** Pin / unpin a library asset for this chat; both resolve to { pins: [...] }. */
  pinAsset: (bid, cid, assetId) => post(`/api/brands/${bid}/chats/${cid}/pins`, { asset_id: assetId }),
  unpinAsset: (bid, cid, assetId) => del(`/api/brands/${bid}/chats/${cid}/pins/${encodeURIComponent(assetId)}`),
  answerQuestion: (bid, cid, mid, answer) => post(`/api/brands/${bid}/chats/${cid}/messages/${encodeURIComponent(mid)}/answer`, { answer }),
  removeChatRef: (bid, cid, refId) => del(`/api/brands/${bid}/chats/${cid}/refs/${encodeURIComponent(refId)}`),
  fileUrl,
};
