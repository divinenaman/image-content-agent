import React, { useEffect, useMemo, useState } from "react";
import { fileUrl } from "../lib/fileUrl";
import { studioReference, studioSteps, WIREFRAME_BACKDROP } from "../lib/studioSteps";
import { zoomProps } from "../lib/zoom";

const STEP_MS = 1300;

/**
 * Studio — how one variant was made, step by step in its real order
 * (lib/studioSteps), each image shown on its own, beside the prompt and the
 * reference actually sent to the image model.
 */
export default function StudioPanel({ job }) {
  const variants = useMemo(
    () => (job?.variants || []).filter((v) => v.image || v.ref_image || v.fill_prompt),
    [job]
  );
  const [vid, setVid] = useState("");
  const activeId = vid && variants.some((v) => v.id === vid) ? vid : job?.selected || variants[0]?.id || "";
  const v = variants.find((x) => x.id === activeId);

  const steps = useMemo(() => studioSteps(v), [v]);
  // replay: walk through the steps once, ending on the final design
  const [phase, setPhase] = useState(0);
  const [auto, setAuto] = useState(0);
  const count = steps.length;
  useEffect(() => {
    if (!count) return undefined;
    setPhase(0);
    const timers = Array.from({ length: count - 1 }, (_, i) => setTimeout(() => setPhase(i + 1), STEP_MS * (i + 1)));
    return () => timers.forEach(clearTimeout);
  }, [activeId, auto, count]);

  const [copied, setCopied] = useState(false);
  const copyPrompt = async () => {
    try {
      await navigator.clipboard.writeText(v?.fill_prompt || "");
      setCopied(true);
      setTimeout(() => setCopied(false), 1600);
    } catch {
      /* clipboard blocked — the text is selectable anyway */
    }
  };

  if (!v) return null;

  const step = steps[Math.min(phase, steps.length - 1)];
  const reference = studioReference(v);
  const modelReference = fileUrl(reference.src);
  const bgFirst = v.trajectory === "bg";
  const aspectRatio = (v.brief?.ratio || job?.ratio || "1:1").replace(":", " / ");

  return (
    <div style={{ background: "#fff", border: "1px solid #dfe5f1", borderRadius: 18, padding: 18, marginBottom: 18, boxShadow: "0 6px 22px rgba(11,26,58,0.06)" }}>
      {/* variant chips */}
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12, marginBottom: 14, flexWrap: "wrap" }}>
        <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
          <span style={{ fontWeight: 800, fontSize: 15 }}>Studio</span>
          {variants.map((x) => (
            <button
              key={x.id}
              onClick={() => setVid(x.id)}
              style={{
                border: x.id === activeId ? "1.5px solid #00a3e0" : "1px solid #dfe5f1",
                background: x.id === activeId ? "#eaf7ff" : "#fff",
                color: "#0b1a3a",
                borderRadius: 999,
                padding: "5px 12px",
                fontSize: 12,
                fontWeight: 700,
                cursor: "pointer",
              }}
            >
              {x.id.split("_").pop()} · {(x.brief?.copy?.headline || x.prompt || "").slice(0, 26)}
            </button>
          ))}
        </div>
        <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
          <div style={{ display: "flex", border: "1px solid #dfe5f1", borderRadius: 999, overflow: "hidden" }}>
            {steps.map((s, i) => (
              <button
                key={s.key}
                onClick={() => setPhase(i)}
                style={{
                  border: "none",
                  background: step?.key === s.key ? "#0b1a3a" : "#fff",
                  color: step?.key === s.key ? "#fff" : "#0b1a3a",
                  padding: "6px 12px",
                  fontSize: 12,
                  fontWeight: 700,
                  cursor: "pointer",
                }}
              >
                {i + 1}. {s.label}
              </button>
            ))}
          </div>
          <button
            onClick={() => setAuto((a) => a + 1)}
            title="Replay the build"
            style={{ border: "1px solid #dfe5f1", background: "#fff", borderRadius: 999, padding: "6px 12px", fontSize: 12, fontWeight: 700, cursor: "pointer" }}
          >
            ⟳ replay
          </button>
        </div>
      </div>

      <div style={{ display: "grid", gridTemplateColumns: "minmax(0,1.15fr) minmax(0,1fr)", gap: 18, alignItems: "start" }}>
        {/* ── staged canvas ── */}
        <div>
          <div
            style={{
              position: "relative",
              borderRadius: 14,
              overflow: "hidden",
              border: "1px solid #e6ecf7",
              background: step?.transparent ? WIREFRAME_BACKDROP : "#f4f6fb",
              aspectRatio,
            }}
          >
            {step && (
              <img
                key={step.key}
                src={fileUrl(step.src)}
                alt={step.label}
                {...zoomProps(fileUrl(step.src), step.label)}
                style={{ position: "absolute", inset: 0, width: "100%", height: "100%", objectFit: "contain", cursor: "zoom-in" }}
              />
            )}
            <div
              style={{
                position: "absolute",
                left: 12,
                bottom: 12,
                display: "flex",
                gap: 8,
                alignItems: "center",
                background: "rgba(11,26,58,0.82)",
                color: "#fff",
                borderRadius: 999,
                padding: "6px 14px",
                fontSize: 12,
                fontWeight: 700,
                backdropFilter: "blur(4px)",
              }}
            >
              <span style={{ width: 8, height: 8, borderRadius: 99, background: step?.key === "design" ? "#34d399" : "#fbbf24", display: "inline-block" }} />
              {step ? `${steps.indexOf(step) + 1} · ${step.label}` : "nothing recorded yet"}
            </div>
          </div>
          <div style={{ display: "flex", gap: 10, marginTop: 10, fontSize: 12, opacity: 0.7, flexWrap: "wrap" }}>
            <span>{step?.caption}</span>
            <span>
              <b>flow:</b> {bgFirst
                ? "background-first: the model paints a clean scene from the prompt → the art director places copy, art and logo on it"
                : "layout-first: layout planned → the model paints around a reference of the art and logo → real copy, art and logo composited on top"}
              {v.fill_model ? ` · ${v.fill_model}` : ""}
            </span>
          </div>
          {v.fill_error && (
            <div style={{ marginTop: 10, padding: "10px 14px", border: "1px solid #fca5a5", borderRadius: 10, background: "#fef2f2", color: "#991b1b", fontSize: 12 }}>
              <b>No AI background was generated for this variant.</b> It is showing the flat-field fallback.
              <div style={{ marginTop: 4, opacity: 0.85 }}>{v.fill_error}</div>
            </div>
          )}
        </div>

        {/* ── prompt + reference, side by side with the canvas ── */}
        <div style={{ display: "grid", gap: 14 }}>
          <div style={{ border: "1px solid #e6ecf7", borderRadius: 14, overflow: "hidden" }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", padding: "10px 14px", background: "#f7f9fd", borderBottom: "1px solid #e6ecf7" }}>
              <span style={{ fontWeight: 800, fontSize: 13 }}>Background prompt</span>
              <button
                onClick={copyPrompt}
                style={{
                  border: copied ? "1px solid #34d399" : "1px solid #dfe5f1",
                  background: copied ? "#ecfdf5" : "#fff",
                  color: copied ? "#15803d" : "#0b1a3a",
                  borderRadius: 8,
                  padding: "5px 12px",
                  fontSize: 12,
                  fontWeight: 800,
                  cursor: "pointer",
                }}
              >
                {copied ? "copied ✓" : "copy prompt"}
              </button>
            </div>
            <pre
              style={{
                margin: 0,
                padding: 14,
                maxHeight: 320,
                overflow: "auto",
                fontSize: 11.5,
                lineHeight: 1.55,
                fontFamily: "ui-monospace, SFMono-Regular, Menlo, monospace",
                whiteSpace: "pre-wrap",
                wordBreak: "break-word",
                color: "#1e293b",
                background: "#fff",
              }}
            >
              {v.fill_prompt || "(no prompt captured for this run)"}
            </pre>
          </div>

          <div style={{ border: "1px solid #e6ecf7", borderRadius: 14, overflow: "hidden" }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", padding: "10px 14px", background: "#f7f9fd", borderBottom: "1px solid #e6ecf7" }}>
              <span style={{ fontWeight: 800, fontSize: 13 }}>
                {modelReference ? "Reference image sent to the model" : "No reference image sent"}
              </span>
              {modelReference && (
                <a href={modelReference} download style={{ fontSize: 12, fontWeight: 800, color: "#00a3e0", textDecoration: "none" }}>
                  download ↓
                </a>
              )}
            </div>
            <div style={{ padding: 12, background: "#f7f9fd" }}>
              {modelReference ? (
                <img
                  src={modelReference}
                  alt="wireframe reference"
                  title="click to zoom"
                  {...zoomProps(modelReference, "wireframe reference")}
                  style={{ width: "100%", display: "block", borderRadius: 10, border: "1px solid #e6ecf7", cursor: "zoom-in" }}
                />
              ) : (
                <div style={{ opacity: 0.55, fontSize: 12, padding: 12 }}>The model got the prompt only.</div>
              )}
              <div style={{ fontSize: 11.5, opacity: 0.65, marginTop: 8 }}>
                {reference.caption} Canvas {(v.brief?.ratio || job?.ratio || "1:1")}.
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
