import React from "react";
import { api, fileUrl } from "../api";

/**
 * What the next design will use beyond the library: style references
 * added in this chat and library assets the user pinned. Each removable.
 * @param {{ brandId: string, refs: object[], pins: object[], busy: boolean,
 *           onRemoveRef: (id: string) => void, onUnpin: (id: string) => void }} props
 */
export default function ChatAttachments({ brandId, refs, pins, busy, onRemoveRef, onUnpin }) {
  if (!refs.length && !pins.length) return null;
  return (
    <div className="chat-refs" role="group" aria-label="Used in the next design">
      <span className="chat-refs-label">Used in the next design</span>
      {refs.map((r) => (
        <span key={`ref-${r.id}`} className="chat-ref" title={`Style reference: ${r.name}`}>
          <img src={fileUrl(r.path)} alt={r.name} />
          <span className="chat-ref-tag">ref</span>
          <button aria-label={`Remove reference ${r.name}`} title="Remove" onClick={() => onRemoveRef(r.id)} disabled={busy}>×</button>
        </span>
      ))}
      {pins.map((p) => (
        <span key={`pin-${p.id}`} className="chat-ref pinned" title={`Pinned ${p.cls === "reference" ? "reference" : "asset"}: ${p.name}`}>
          <img src={p.png ? fileUrl(p.png) : api.refUrl(brandId, p.id)} alt={p.name} />
          <span className="chat-ref-tag">📌 {p.cls === "reference" ? "ref" : "asset"}</span>
          <button aria-label={`Unpin ${p.name}`} title="Unpin" onClick={() => onUnpin(p.id)} disabled={busy}>×</button>
        </span>
      ))}
    </div>
  );
}
