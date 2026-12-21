import React, { useState } from "react";
import { fileUrl } from "../api";
import { zoomProps } from "../lib/zoom";
import { pinnedIds } from "../lib/curation";

/**
 * Assets found in the library, each with a pin: pinned assets are always
 * in the next design's shortlist.
 * @param {{ assets: {id: string, name: string, path: string}[], pins: object[],
 *           onTogglePin: (asset: object, pinned: boolean) => Promise<void> }} props
 */
export default function AssetResults({ assets, pins, onTogglePin }) {
  const pinned = pinnedIds(pins);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const toggle = async (a) => {
    setBusy(a.id);
    setError("");
    try {
      await onTogglePin(a, pinned.has(a.id));
    } catch (e) {
      setError(`could not ${pinned.has(a.id) ? "unpin" : "pin"} ${a.name}: ${e instanceof Error ? e.message : e}`);
    } finally {
      setBusy("");
    }
  };
  return (
    <>
      <div className="step-imgs">
        {assets.map((a) => {
          const on = pinned.has(a.id);
          return (
            <figure key={a.id} className={on ? "pinned" : ""}>
              {a.path && <img src={fileUrl(a.path)} alt={a.name} loading="lazy" {...zoomProps(fileUrl(a.path), a.name)} />}
              <figcaption>{a.name}</figcaption>
              <button type="button" className={`asset-pin${on ? " on" : ""}`} onClick={() => toggle(a)} disabled={busy === a.id}
                      aria-pressed={on} aria-label={on ? `Unpin ${a.name}` : `Pin ${a.name} for the next design`}>
                {on ? "📌 Pinned" : "Pin"}
              </button>
            </figure>
          );
        })}
      </div>
      {error && <div className="chat-error" role="alert">{error}</div>}
    </>
  );
}
