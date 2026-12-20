import React, { useState } from "react";
import { api, fileUrl } from "../api";
import { zoomProps } from "../lib/zoom";
import { classOf, isUserLocked, otherClass, styleCardLines, styleCardSummary } from "../lib/assetClass";

/**
 * One asset in the brand library, with its Element ⇄ Reference switch.
 * @param {{ brandId: string, asset: object, onChanged: (asset: object) => void }} props
 */
export default function AssetCard({ brandId, asset: a, onChanged }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const cls = classOf(a);
  const isRef = cls === "reference";
  const card = styleCardLines(a.style_card);
  const summary = isRef ? styleCardSummary(a.style_card) : "";
  const caption = [a.name, ...card].join(" — ");

  const toggle = async () => {
    setBusy(true);
    setError("");
    try {
      onChanged(await api.setAssetClass(brandId, a.id, otherClass(cls)));
    } catch (e) {
      setError(e instanceof Error ? e.message : "not changed");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className={`asset-card${isRef ? " ref" : ""}`} title={isRef && card.length ? card.join("\n") : undefined}>
      {a.png ? (
        <img src={fileUrl(a.png)} alt={a.name} {...zoomProps(fileUrl(a.png), caption)} className="asset-card-img" />
      ) : (
        <div className="asset-card-img" />
      )}
      <div className="asset-card-body">
        <div className="asset-card-head">
          <span className={`asset-cls ${cls}`}>{isRef ? "Reference" : "Element"}</span>
          {isUserLocked(a) && <span className="asset-lock" title="You chose this; re-indexing keeps it">🔒 yours</span>}
          <button className="asset-toggle" onClick={toggle} disabled={busy}
                  aria-label={`Use ${a.name} as ${isRef ? "element" : "reference"}`}>
            {busy ? "…" : isRef ? "⇄ Use as element" : "⇄ Use as reference"}
          </button>
        </div>
        {error && <div className="asset-err" role="alert">{error}</div>}
        <div style={{ fontWeight: 700 }}>{a.name.slice(0, 30)}</div>
        <div style={{ opacity: 0.6 }}>{a.kind} · {a.folder || "(root)"}</div>
        {summary && <div className="asset-style">{summary}</div>}
        <div style={{ marginTop: 4, opacity: 0.8 }}>{a.semantic}</div>
        <div style={{ marginTop: 4, display: "flex", gap: 4, flexWrap: "wrap" }}>
          {(a.colors || []).slice(0, 4).map((c) => (
            <span key={c} style={{ background: c, width: 14, height: 14, borderRadius: 4, border: "1px solid #ddd" }} />
          ))}
        </div>
        {!isRef && <div style={{ marginTop: 4, opacity: 0.65 }}>uses: {(a.use_cases || []).slice(0, 3).join(", ")}</div>}
        {!!(a.mismatches || []).length && <div style={{ marginTop: 4, color: "#b91c1c" }}>⚠ {a.mismatches[0]}</div>}
        <div style={{ marginTop: 4, opacity: 0.5 }}>rules: {(a.rule_refs || []).slice(0, 2).join(", ") || "—"}</div>
      </div>
    </div>
  );
}
