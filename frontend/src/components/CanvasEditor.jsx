import React, { useEffect, useMemo, useRef, useState } from "react";
import { Stage, Layer, Image as KImage, Text, Rect, Ellipse, Group, Label, Tag } from "react-konva";
import { fileUrl } from "../lib/fileUrl";
import { openZoom } from "../lib/zoom";
import { linkedLayers } from "../lib/layers";
import { api } from "../api";
import { editedStyle, fontFamily, fontStem } from "../lib/textStyle";
import { outlineCanvas, outlineSpec } from "../lib/outline";
import JudgeDiffPanel from "./JudgeDiffPanel";
import TrailPanel from "./TrailPanel";

const TYPE_COLOR = { text: "#6366f1", image: "#0ea5e9", shape: "#f59e0b", raster: "#0b1a3a" };

function useImage(src) {
  const [img, setImg] = useState(null);
  useEffect(() => {
    if (!src) return setImg(null);
    const i = new window.Image();
    i.crossOrigin = "anonymous";
    i.onload = () => setImg(i);
    i.onerror = () => setImg(null);
    i.src = src;
  }, [src]);
  return img;
}

// Konva drops lines that overflow a fixed text height: let the frame grow to
// its lines and stay centred on the layer box (the raster render does the same).
function textFrame(l, h) {
  const n = l.style?.lines?.length || String(l.content || "").split("\n").length || 1;
  const need = n * (l.style?.size || 24) * (l.style?.lineGap || l.style?.lineHeight || 1.15);
  return need > h ? { height: need, y: -(need - h) / 2 } : { height: h };
}

// one FontFace load per font file, shared by every editor on the page
const fontLoads = new Map();
function loadFont(src) {
  if (!fontLoads.has(src)) {
    let p;
    try {
      // a range lets one variable font file serve every weight (not a faked bold)
      p = new FontFace(fontStem(src), `url(${src})`, { weight: "100 1000" }).load().then((f) => {
        document.fonts.add(f);
        return f;
      });
    } catch (e) {
      p = Promise.reject(e);
    }
    fontLoads.set(src, p);
  }
  return fontLoads.get(src);
}

/**
 * Display type as the server set it (layout/typeset.py): one Konva text per
 * line at its exact size, tracking, outline, highlight and tilt.
 * @param {{ layer: object, w: number, h: number, tick: number }} props
 */
function DisplayRuns({ layer, w, h, tick }) {
  const rot = layer.style?.rotation || 0;
  return (
    <Group x={w / 2} y={h / 2} offsetX={w / 2} offsetY={h / 2} rotation={rot}>
      {layer.style.runs.map((r, i) => {
        const pad = r.size * 0.18;
        return (
          <Group key={`${i}-${tick}`} x={r.x + r.w / 2} y={r.y + r.size / 2} offsetX={r.w / 2} offsetY={r.size / 2} rotation={r.rotation || 0}>
            {r.highlight && <Rect x={-pad} y={r.size * 0.05} width={r.w + 2 * pad} height={r.size * 1.07} fill={r.highlight} listening={false} />}
            <Text
              text={r.text}
              fontSize={r.size}
              fontFamily={fontFamily(r)}
              fontStyle={String(r.weight || 400)}
              letterSpacing={r.tracking || 0}
              fill={r.color || undefined}
              stroke={r.stroke || undefined}
              strokeWidth={r.stroke ? r.stroke_width * 2 : 0}
              fillAfterStrokeEnabled
              listening={false}
            />
          </Group>
        );
      })}
    </Group>
  );
}

/**
 * @param {{ job: object, manifest: object, variantId?: string, brandId?: string, draft?: string,
 *   onSaved?: (draft: string) => void, onDirtyChange?: (dirty: boolean) => void }} props
 * Save shows only when brandId and draft are given.
 */
export default function CanvasEditor({ job, manifest, variantId, brandId, draft, onSaved, onDirtyChange }) {
  const [layers, setLayers] = useState([]);
  const [sel, setSel] = useState(-1);
  const [hover, setHover] = useState(-1);
  const [scale, setScale] = useState(0.55);
  const [mode, setMode] = useState("composite");
  const [sideTab, setSideTab] = useState("layers");
  const [fontsTick, setFontsTick] = useState(0); // re-measure text once brand fonts arrive
  const [dirty, setDirty] = useState(false);
  const [save, setSave] = useState({ state: "idle", error: "" });
  const [exporting, setExporting] = useState(false);
  const stageRef = useRef();
  const wrapRef = useRef(null);
  const design = layers.find((l) => l.role === "design" || l.role === "background");
  const designImg = useImage(fileUrl(design?.src));
  const W = manifest?.canvas?.w || 1024;
  const H = manifest?.canvas?.h || 1024;
  const variant = (job?.variants || []).find((v) => v.id === (variantId || job?.selected)) || job?.variants?.[0];

  useEffect(() => {
    setLayers(manifest?.layers || []);
    setSel(-1);
    setDirty(false);
    setSave({ state: "idle", error: "" });
  }, [manifest]);

  useEffect(() => {
    onDirtyChange?.(dirty);
  }, [dirty, onDirtyChange]);

  // leaving the page with unsaved layer edits asks first
  useEffect(() => {
    if (!dirty) return undefined;
    const warn = (e) => {
      e.preventDefault();
      e.returnValue = "";
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  // export once the composite, overlay-free frame is on the stage, at the
  // manifest's native size, then put the view back
  useEffect(() => {
    if (!exporting) return;
    try {
      const uri = stageRef.current.toDataURL({ pixelRatio: 1 / scale });
      const a = document.createElement("a");
      a.href = uri;
      a.download = `${variantId || "design"}.png`;
      a.click();
    } catch (e) {
      setSave({ state: "error", error: `export failed: ${e instanceof Error ? e.message : e}` });
    } finally {
      setExporting(false);
    }
  }, [exporting, scale, variantId]);

  useEffect(() => {
    const srcs = new Set();
    (manifest?.layers || []).forEach((l) => {
      if (l.style?.font_src) srcs.add(l.style.font_src);
      (l.style?.runs || []).forEach((r) => r.font_src && srcs.add(r.font_src));
    });
    let alive = true;
    srcs.forEach((src) =>
      loadFont(src)
        .then(() => alive && setFontsTick((t) => t + 1))
        .catch((e) => console.warn(`font ${src} unavailable, CSS fallback applies`, e))
    );
    return () => {
      alive = false;
    };
  }, [manifest]);

  useEffect(() => {
    const fit = () => {
      const el = wrapRef.current;
      if (!el) return;
      setScale(Math.min((el.clientWidth - 60) / W, (el.clientHeight - 60) / H, 1) || 0.55);
    };
    fit();
    window.addEventListener("resize", fit);
    return () => window.removeEventListener("resize", fit);
  }, [W, H, manifest]);

  if (!manifest) {
    return <div style={{ opacity: 0.55, padding: 40, textAlign: "center" }}>Select a variant to open the editable canvas.</div>;
  }

  const update = (i, patch) => {
    setDirty(true);
    setLayers((ls) => ls.map((l, idx) => (idx === i ? { ...l, ...patch } : l)));
  };
  // move a layer and everything bound to it (a CTA label and its pill, a card
  // and the text/icons inside it) by the same delta, live while dragging
  const moveTo = (i, nx, ny) =>
    setLayers((ls) => {
      const [x0, y0] = ls[i].bbox;
      const dx = nx - x0;
      const dy = ny - y0;
      if (!dx && !dy) return ls;
      setDirty(true);
      const linked = new Set([i, ...linkedLayers(i, ls)]);
      return ls.map((l, idx) =>
        linked.has(idx) ? { ...l, bbox: [l.bbox[0] + dx, l.bbox[1] + dy, l.bbox[2], l.bbox[3]] } : l
      );
    });

  const exportPNG = () => setExporting(true);

  const saveDraft = async () => {
    setSave({ state: "saving", error: "" });
    try {
      const r = await api.saveManifest(brandId, job?.id || manifest.job_id, draft, { ...manifest, layers });
      setDirty(false);
      setSave({ state: "saved", error: "" });
      onSaved?.(r.draft);
    } catch (e) {
      const busy = e?.status === 409 ? "busy — try again in a moment" : "";
      setSave({ state: "error", error: busy || (e instanceof Error ? e.message : String(e)) });
    }
  };
  const canSave = !!(brandId && draft);
  const view = exporting ? "composite" : mode;

  const exportJson = () => {
    const blob = new Blob([JSON.stringify({ ...manifest, layers }, null, 2)], { type: "application/json" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `${job?.id || "design"}_manifest.json`;
    a.click();
  };

  const failCount = (variant?.best_report?.items || []).filter((i) => !i.pass).length;

  return (
    <div style={{ display: "grid", gridTemplateColumns: "1fr 320px", gap: 16, height: "100%", minHeight: 0 }}>
      <div ref={wrapRef} style={{ background: "#e9edf6", borderRadius: 16, padding: 16, overflow: "auto", display: "flex", flexDirection: "column", alignItems: "center", gap: 10 }}>
        <div style={{ display: "flex", gap: 6, alignItems: "center", alignSelf: "stretch", justifyContent: "space-between" }}>
          <div style={{ display: "flex", gap: 6 }}>
            {["composite", "ghost", "layers"].map((m) => (
              <button key={m} onClick={() => setMode(m)} style={btn(mode === m)}>{m}</button>
            ))}
          </div>
          <div style={{ display: "flex", gap: 6 }}>
            <button style={btn(false)} aria-label="zoom out" onClick={() => setScale((s) => Math.max(0.2, s - 0.1))}>−</button>
            <button style={btn(false)} aria-label="zoom in" onClick={() => setScale((s) => Math.min(1.5, s + 0.1))}>+</button>
            {design?.src && <button style={btn(false)} onClick={() => openZoom(fileUrl(design.src), "design raster")}>Zoom</button>}
            <button style={btn(false)} onClick={exportPNG} disabled={exporting}>Export PNG</button>
            {canSave && (
              <button style={btn(dirty)} onClick={saveDraft} disabled={!dirty || save.state === "saving"}>
                {save.state === "saving" ? "Saving…" : dirty ? "Save" : save.state === "saved" ? "Saved" : "Save"}
              </button>
            )}
          </div>
        </div>
        {save.state === "error" && <div role="alert" style={{ color: "#b42318", fontSize: 12, alignSelf: "stretch" }}>{save.error}</div>}
        {/* checkerboard always visible behind the stage — shows transparency in ghost/layers mode */}
        <div style={{
          background: "repeating-conic-gradient(#c8cdd8 0% 25%, #e9edf6 0% 50%) 0 0 / 20px 20px",
          borderRadius: 10,
          lineHeight: 0,
        }}>
        <Stage ref={stageRef} width={W * scale} height={H * scale} scaleX={scale} scaleY={scale} onMouseDown={(e) => { if (e.target === e.target.getStage()) setSel(-1); }}>
          <Layer>
            {view !== "layers" && design?.visible !== false && designImg ? <KImage image={designImg} width={W} height={H} opacity={view === "ghost" ? 0.35 : 1} /> : null}
            {layers.map((l, i) => {
              if (l.type === "raster") return null;
              if (l.visible === false) return null;
              const [x, y, w, h] = l.bbox;
              const baked = l.baked && l.type === "text";
              if (l.type === "image") {
                return (
                  <LayerImage key={i} layer={l} x={x} y={y} w={w} h={h} onSelect={() => setSel(i)} onHover={(on) => setHover(on ? i : -1)} onChange={(p) => moveTo(i, p[0], p[1])} />
                );
              }
              if (l.type === "shape") {
                return (
                  <LayerShape key={i} layer={l} x={x} y={y} w={w} h={h} onSelect={() => setSel(i)} onHover={(on) => setHover(on ? i : -1)} onChange={(p) => moveTo(i, p[0], p[1])} />
                );
              }
              return (
                <Group key={i} x={x} y={y} draggable={!l.locked && !baked} onDragMove={(e) => moveTo(i, e.target.x(), e.target.y())} onDragEnd={(e) => moveTo(i, e.target.x(), e.target.y())} onClick={() => setSel(i)} onTap={() => setSel(i)} onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover(-1)}>
                  <Rect width={w} height={h} fill="transparent" />
                  {!baked && l.role === "cta" && l.style?.draw_bg !== false && <Rect width={w} height={h} fill="#0b1a3a" cornerRadius={h / 2} />}
                  {!baked && l.style?.runs?.length ? <DisplayRuns layer={l} w={w} h={h} tick={fontsTick} /> : null}
                  {!baked && !l.style?.runs?.length && (
                    <Text
                      key={`t-${fontsTick}`}
                      text={(l.style?.lines?.length ? l.style.lines : String(l.content || "").split("\n")).join("\n")}
                      width={w}
                      {...textFrame(l, h)}
                      wrap={l.style?.lines?.length ? "none" : "word"}
                      verticalAlign="middle"
                      padding={l.style?.padding ?? 0}
                      lineHeight={l.style?.lineGap || l.style?.lineHeight || 1.15}
                      fill={l.style?.color || (l.role === "cta" ? "#ffffff" : "#111111")}
                      fontStyle={String(l.style?.weight || 400)}
                      fontFamily={fontFamily(l.style || {}, l.style?.fallback || "sans-serif")}
                      fontSize={l.style?.size || 24}
                      align={l.style?.align || (l.role === "cta" ? "center" : "left")}
                    />
                  )}
                </Group>
              );
            })}
          </Layer>
          {/* selection, hover and role labels: a layer of their own, left out of exports */}
          <Layer listening={false} visible={!exporting}>
            {layers.map((l, i) => {
              if (l.type === "raster" || l.visible === false || !l.bbox) return null;
              const [x, y, w, h] = l.bbox;
              const active = i === sel;
              const hovered = i === hover;
              return (
                <React.Fragment key={i}>
                  {(active || hovered) && <Rect x={x} y={y} width={w} height={h} stroke="#00a3e0" dash={[6, 4]} strokeWidth={2} />}
                  {(active || hovered || view === "layers") && (
                    <RoleBox x={x} y={y} w={w} h={h} role={l.role + (l.baked && l.type === "text" ? " · baked" : "")} color={TYPE_COLOR[l.type]} dashed={!active} />
                  )}
                </React.Fragment>
              );
            })}
          </Layer>
        </Stage>
      </div>
      </div>

      <aside style={{ background: "#fff", borderRadius: 16, padding: 14, overflow: "auto", border: "1px solid #dfe5f1", display: "flex", flexDirection: "column", gap: 10 }}>
        <div style={{ display: "flex", gap: 6 }}>
          {["layers", "diff", "trail"].map((t) => (
            <button
              key={t}
              onClick={() => setSideTab(t)}
              style={{ ...btn(sideTab === t), flex: 1, textTransform: "capitalize" }}
            >
              {t === "diff" ? `diff${failCount ? ` (${failCount})` : ""}` : t}
            </button>
          ))}
        </div>

        {sideTab === "layers" && (
          <div>
            {manifest?.pending_layers && (
              <div style={{ background: "#fffbeb", border: "1px solid #fcd34d", borderRadius: 8, padding: "6px 10px", fontSize: 11, marginBottom: 8 }}>
                ⚡ layers assembling — background + pieces land shortly
              </div>
            )}
            {layers.map((l, i) => (
              <div
                key={i}
                role="button"
                tabIndex={0}
                aria-pressed={sel === i}
                aria-label={`${l.type} layer ${l.role}`}
                onClick={() => setSel(i)}
                onKeyDown={(e) => {
                  if (e.target !== e.currentTarget) return; // typing in the textarea
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    setSel(i);
                  }
                }}
                onMouseEnter={() => setHover(i)}
                onMouseLeave={() => setHover(-1)}
                style={{ padding: "8px 10px", borderRadius: 10, marginBottom: 6, cursor: "pointer", background: sel === i ? "#e8efff" : hover === i ? "#f0f7ff" : "#f7f9fd", border: sel === i ? "1px solid #93c5fd" : "1px solid #e6ecf7" }}
              >
                <div style={{ display: "flex", alignItems: "center", gap: 6, fontWeight: 700, fontSize: 13 }}>
                  <span style={{ background: TYPE_COLOR[l.type] || "#94a3b8", color: "#fff", borderRadius: 4, padding: "1px 6px", fontSize: 10, letterSpacing: 0.4 }}>{l.type}</span>
                  <span style={{ flex: 1, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{l.role}{l.locked ? " 🔒" : ""}{l.baked ? " · baked" : ""}</span>
                  <button
                    type="button"
                    onClick={(e) => { e.stopPropagation(); update(i, { visible: l.visible === false }); }}
                    onKeyDown={(e) => e.stopPropagation()}
                    title={l.visible === false ? "show layer" : "hide layer"}
                    aria-label={l.visible === false ? `show ${l.role} layer` : `hide ${l.role} layer`}
                    aria-pressed={l.visible !== false}
                    style={{ opacity: l.visible === false ? 0.3 : 0.8, fontSize: 13, background: "none", border: "none", padding: 0, cursor: "pointer" }}
                  >
                    {l.visible === false ? "🚫" : "👁"}
                  </button>
                </div>
                <div style={{ fontSize: 10, opacity: 0.5, marginTop: 2 }}>
                  box [{Math.round(l.bbox[0])}, {Math.round(l.bbox[1])}, {Math.round(l.bbox[2])}×{Math.round(l.bbox[3])}]
                  {l.style?.placed_by ? ` · ${l.style.placed_by}` : ""}
                </div>
                <div style={{ fontSize: 11, opacity: 0.65, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                  {(l.content || l.asset_id || l.src || "").slice(0, 42)}
                </div>
                {sel === i && l.type === "text" && !l.baked && (
                  <textarea aria-label={`${l.role} text`} value={l.content} onClick={(e) => e.stopPropagation()} onChange={(e) => update(i, { content: e.target.value, style: editedStyle(l.style, e.target.value) })} rows={3} style={{ width: "100%", marginTop: 6, font: "inherit", borderRadius: 6, border: "1px solid #dfe5f1", padding: 6 }} />
                )}
              </div>
            ))}
            <button onClick={exportJson} style={{ ...btn(false), width: "100%", marginTop: 8 }}>Export manifest</button>
          </div>
        )}

        {sideTab === "diff" && <JudgeDiffPanel variant={variant} brief={variant?.brief} />}

        {sideTab === "trail" && <TrailPanel job={job} />}
      </aside>
    </div>
  );
}

function LayerImage({ layer, x, y, w, h, onSelect, onHover, onChange }) {
  const img = useImage(fileUrl(layer.src));
  const rot = Number(layer.style?.rotation) || 0; // degrees clockwise, centre-pivoted
  const spec = outlineSpec(layer.style?.outline);
  const ring = useMemo(() => (img && spec ? outlineCanvas(img, w, h, spec) : null), [img, w, h, spec?.color, spec?.width]);
  return (
    <Group x={x} y={y} draggable={!layer.locked} onClick={onSelect} onTap={onSelect} onMouseEnter={() => onHover(true)} onMouseLeave={() => onHover(false)} onDragMove={(e) => onChange([e.target.x(), e.target.y(), w, h])} onDragEnd={(e) => onChange([e.target.x(), e.target.y(), w, h])}>
      {ring ? <KImage image={ring} width={ring.width} height={ring.height} x={w / 2} y={h / 2} offsetX={ring.width / 2} offsetY={ring.height / 2} rotation={rot} listening={false} /> : null}
      {img ? <KImage image={img} width={w} height={h} x={w / 2} y={h / 2} offsetX={w / 2} offsetY={h / 2} rotation={rot} /> : <Rect width={w} height={h} fill="#dfe5f1" />}
    </Group>
  );
}

function LayerShape({ layer, x, y, w, h, onSelect, onHover, onChange }) {
  const st = layer.style || {};
  const shape = String(st.shape || "rect").toLowerCase();
  const noPaint = (v) => ["none", "null", "transparent"].includes(String(v ?? "").trim().toLowerCase());
  const fill = noPaint(st.fill) ? undefined : st.fill || "#0b1a3a"; // "none" = hollow ring, not a black blob
  const stroke = noPaint(st.stroke) ? undefined : st.stroke || undefined;
  const strokeWidth = st.strokeWidth || 0;
  const rot = Number(st.rotation) || 0; // degrees clockwise, centre-pivoted
  const common = { fill, stroke, strokeWidth, width: w, height: h };
  return (
    <Group x={x} y={y} draggable={!layer.locked} onClick={onSelect} onTap={onSelect} onMouseEnter={() => onHover(true)} onMouseLeave={() => onHover(false)} onDragMove={(e) => onChange([e.target.x(), e.target.y(), w, h])} onDragEnd={(e) => onChange([e.target.x(), e.target.y(), w, h])}>
      <Rect width={w} height={h} fill="transparent" />
      {shape === "circle" ? (
        <Ellipse {...common} radiusX={w / 2} radiusY={h / 2} x={w / 2} y={h / 2} rotation={rot} listening={false} />
      ) : (
        <Rect {...common} x={w / 2} y={h / 2} offsetX={w / 2} offsetY={h / 2} rotation={rot} cornerRadius={shape === "pill" ? h / 2 : st.radius || 0} listening={false} />
      )}
    </Group>
  );
}

function RoleBox({ x, y, w, h, role, color, dashed }) {
  return (
    <Group x={x} y={y}>
      <Rect width={w} height={h} stroke={color} strokeWidth={1.5} dash={dashed ? [5, 4] : undefined} listening={false} />
      <Label x={0} y={-22} listening={false}>
        <Tag fill={color} cornerRadius={4} />
        <Text text={` ${role} `} fontSize={12} fill="#fff" padding={2} fontStyle="bold" />
      </Label>
    </Group>
  );
}

const btn = (active) => ({
  border: "1px solid #dfe5f1",
  background: active ? "#0b1a3a" : "#fff",
  color: active ? "#fff" : "#0b1a3a",
  borderRadius: 8,
  padding: "6px 10px",
  cursor: "pointer",
  fontWeight: 700,
  fontSize: 12,
});
