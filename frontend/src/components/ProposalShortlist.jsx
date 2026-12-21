import React from "react";
import { api, fileUrl } from "../api";
import { gapBadge, hasCuration, shortlistOf } from "../lib/curation";

/**
 * "What I'll use": the director's chosen elements and references, and what
 * the library lacked with how each gap is handled.
 * @param {{ m: object, brandId: string }} props
 */
export default function ProposalShortlist({ m, brandId }) {
  if (!hasCuration(m)) return null;
  const { elements, references } = shortlistOf(m);
  const gaps = Array.isArray(m.gaps) ? m.gaps : [];
  return (
    <section className="shortlist" aria-label="What I'll use">
      <div className="plan-section">What I'll use</div>
      {!!elements.length && (
        <ul className="shortlist-items">
          {elements.map((e) => (
            <li key={e.id}>
              <img src={e.png ? fileUrl(e.png) : api.refUrl(brandId, e.id)} alt="" loading="lazy" />
              <div><b>{e.name || e.id}</b>{e.why && <span>{e.why}</span>}</div>
            </li>
          ))}
        </ul>
      )}
      {!!references.length && (
        <>
          <div className="shortlist-sub">References</div>
          <ul className="shortlist-refs">
            {references.map((r) => (
              <li key={r.id}><b>{r.name || r.id}</b>{r.borrow && <span> — borrow {r.borrow}</span>}</li>
            ))}
          </ul>
        </>
      )}
      {!!gaps.length && (
        <>
          <div className="shortlist-sub">Not in the library</div>
          <ul className="shortlist-gaps">
            {gaps.map((g, i) => {
              const badge = gapBadge(g.resolution);
              return (
                <li key={`${g.need}-${i}`}>
                  <span className={`gap-badge ${badge.tone}`}>{badge.label}</span>
                  <b>{g.need}</b>{g.note && <span> — {g.note}</span>}
                </li>
              );
            })}
          </ul>
        </>
      )}
    </section>
  );
}
