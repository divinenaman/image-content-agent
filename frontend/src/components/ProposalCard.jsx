import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { api } from "../api";
import useTypesets from "../lib/useTypesets";
import { expressivenessLine } from "../lib/expressiveness";
import ProposalShortlist from "./ProposalShortlist";
import Working from "./Working";

const RATIOS = ["1:1", "4:5", "9:16", "16:9"];
const VARIANTS = [1, 2, 3, 4];

/**
 * The agent's design proposal. Nothing is made until the user says so:
 *   pending    → edit the brief, number of variants and aspect ratio, then approve
 *   planning   → the creative director plans each variant
 *   planned    → read and edit each plan (copy, scene, assets), then generate
 *   generating → the run card below shows the progress
 * @param {{ m: object, brandId: string, chatId: string }} props
 */
export default function ProposalCard({ m, brandId, chatId }) {
  return (
    <div className="msg step proposal wide">
      <div className="step-head">
        <span className="step-kind">{m.status === "pending" ? "Design proposal" : "Design plan"}</span>
        <span className="proposal-meta">
          {m.variants} variant{m.variants > 1 ? "s" : ""} · {m.ratio}{m.typeset && m.status !== "pending" ? ` · ${m.typeset.replace(/_/g, " ")}` : ""}
        </span>
      </div>
      <ProposalShortlist m={m} brandId={brandId} />
      {m.status === "pending" && <Approve m={m} brandId={brandId} chatId={chatId} />}
      {m.status === "planning" && (
        <Working className="proposal-wait" since={m.planning_since}
                 label={m.stage ? m.stage[0].toUpperCase() + m.stage.slice(1) : `Planning ${m.variants} concept${m.variants > 1 ? "s" : ""}`} />
      )}
      {m.ref_warning && m.status !== "pending" && <div className="proposal-warn">{m.ref_warning}</div>}
      {m.status === "failed" && <div className="chat-error">Planning failed: {m.error || "unknown error"}. Ask again to retry.</div>}
      {(m.status === "planned" || m.status === "generating") && (
        <PlanReview m={m} brandId={brandId} chatId={chatId} locked={m.status === "generating"} />
      )}
    </div>
  );
}

function Approve({ m, brandId, chatId }) {
  const [brief, setBrief] = useState(m.brief || "");
  const [ratio, setRatio] = useState(m.ratio || "4:5");
  const [variants, setVariants] = useState(m.variants || 2);
  const [typeset, setTypeset] = useState(m.typeset || "brand");
  const typesets = useTypesets();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const approve = async () => {
    setBusy(true);
    setError("");
    try {
      await api.approveProposal(brandId, chatId, m.id, { brief, ratio, variants, typeset });
    } catch (e) {
      setError(e instanceof Error ? e.message : "request failed");
      setBusy(false);
    }
  };

  return (
    <div className="proposal-form">
      <label>
        Brief
        <textarea rows={3} value={brief} onChange={(e) => setBrief(e.target.value)} />
      </label>
      <div className="proposal-row">
        <label>
          Variants
          <select value={variants} onChange={(e) => setVariants(Number(e.target.value))}>
            {VARIANTS.map((n) => <option key={n} value={n}>{n}</option>)}
          </select>
        </label>
        <label>
          Aspect ratio
          <select value={ratio} onChange={(e) => setRatio(e.target.value)}>
            {RATIOS.map((r) => <option key={r} value={r}>{r}</option>)}
          </select>
        </label>
        <label>
          Typography
          <select value={typeset} onChange={(e) => setTypeset(e.target.value)}>
            {typesets.map((t) => <option key={t.id} value={t.id} title={t.about}>{t.label}</option>)}
          </select>
        </label>
        <button className="proposal-go" onClick={approve} disabled={busy || !brief.trim()}>
          {busy ? "Approving…" : "Approve and plan"}
        </button>
      </div>
      {error && <div className="chat-error">{error}</div>}
    </div>
  );
}

/** Every planned variant with its copy, scene and brand assets, editable. */
function PlanReview({ m, brandId, chatId, locked }) {
  const [plans, setPlans] = useState(null);
  const [ratio, setRatio] = useState(m.ratio);
  const [assets, setAssets] = useState([]);
  const [edits, setEdits] = useState({}); // variant index -> edit
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    let alive = true;
    Promise.all([api.job(brandId, m.job_id), api.assets(brandId)])
      .then(([job, list]) => {
        if (!alive) return;
        setPlans(job.plans || []);
        setRatio(job.ratio || m.ratio);
        setAssets(list.filter((a) => a.png && a.kind !== "doc"));
      })
      .catch((e) => alive && setError(e instanceof Error ? e.message : "could not load the plan"));
    return () => {
      alive = false;
    };
  }, [brandId, m.job_id]);

  const change = (k, fn) => setEdits((all) => ({ ...all, [k]: fn({ variant: k, ...(all[k] || {}) }) }));

  const generate = async () => {
    setBusy(true);
    setError("");
    try {
      await api.generateFromPlan(brandId, chatId, m.id, Object.values(edits));
    } catch (e) {
      setError(e instanceof Error ? e.message : "request failed");
      setBusy(false);
    }
  };

  if (!plans) return <div className="proposal-wait">{error || "Loading the plan…"}</div>;
  return (
    <div className="plan-review">
      <p className="plan-brief">{m.brief}</p>
      <div className="plan-grid">
        {plans.map((p, k) => (
          <VariantPlan key={k} k={k} plan={p} ratio={ratio} edit={edits[k] || {}} assets={assets} brandId={brandId}
                       locked={locked} onChange={(fn) => change(k, fn)} />
        ))}
      </div>
      {locked ? (
        <div className="proposal-wait">Generating — progress appears below.</div>
      ) : (
        <div className="proposal-row end">
          {error && <div className="chat-error">{error}</div>}
          <button className="proposal-go" onClick={generate} disabled={busy}>
            {busy ? "Starting…" : `Generate ${plans.length} design${plans.length > 1 ? "s" : ""}`}
          </button>
        </div>
      )}
    </div>
  );
}

const ROLE_LABEL = { headline: "Headline", sub: "Subline", cta: "Button", body: "Body", stat: "Stat", stat_label: "Stat label", source: "Source" };
const DESIGN_LANGUAGE = [
  ["mood", "Mood"],
  ["typography", "Typography"],
  ["shapes", "Shapes"],
  ["imagery", "Imagery"],
];

function roleLabel(role) {
  const base = role.split("_")[0].replace(/\d+$/, "");
  return ROLE_LABEL[role] || ROLE_LABEL[base] || role.replace(/_/g, " ");
}

/** "top centre · 84% wide" from a fractional [x, y, w, h] rect. */
function where([x, y, w, h]) {
  const cy = y + h / 2;
  const cx = x + w / 2;
  const v = cy < 0.34 ? "top" : cy > 0.66 ? "bottom" : "middle";
  const hz = cx < 0.34 ? "left" : cx > 0.66 ? "right" : "centre";
  return `${v} ${hz} · ${Math.round(w * 100)}% wide, ${Math.round(h * 100)}% tall`;
}

/** "donut 68%", "bars 3, 5, 8", "dots 7 of 10" from a chart spec. */
function chartLabel(c = {}) {
  if (c.type === "bars") return `bars ${(c.values || []).join(", ")}`;
  if (c.type === "dots") return `dots ${c.value} of ${c.total}`;
  return `${c.type} ${c.value}%`;
}

/** "caps · tracked · stacked 3 lines · outline" from a text style. */
function treatments(st = {}) {
  return [
    st.case === "upper" && "caps",
    st.tracking && "tracked",
    st.stack?.length && `stacked ${st.stack.length} lines`,
    st.highlight && `highlight ${st.highlight}`,
    st.stroke && (st.color === "none" ? "outline only" : "outlined"),
    st.rotation && `tilted ${st.rotation}°`,
  ].filter(Boolean).join(" · ");
}

/** Canvas height / width for a "w:h" ratio. */
function aspect(ratio) {
  const [w, h] = String(ratio || "1:1").split(":").map(Number);
  return w > 0 && h > 0 ? h / w : 1;
}

function rows(text, per = 90) {
  const lines = (text || "").split("\n").reduce((n, line) => n + Math.max(1, Math.ceil(line.length / per)), 0);
  return Math.min(14, Math.max(2, lines));
}

/** Text in a box on the map: starts at an estimate, then shrinks until it fits. */
function FitText({ text, start, style, ...rest }) {
  const ref = useRef(null);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    let size = start;
    el.style.fontSize = `${size}cqw`;
    for (let i = 0; i < 24 && (el.scrollHeight > el.clientHeight + 1 || el.scrollWidth > el.clientWidth + 1); i += 1) {
      size *= 0.9;
      el.style.fontSize = `${size}cqw`;
    }
  }, [text, start]);
  return <div ref={ref} style={style} {...rest}>{text}</div>;
}

function Swatch({ hex }) {
  return hex ? <span className="plan-swatch" style={{ background: hex }} title={hex} /> : null;
}

/** The plan drawn to scale: every piece at its place, updated as the user edits. */
function LayoutMap({ pieces, ratio, brandId, hover, onHover }) {
  const k = aspect(ratio);
  const fontFor = (p) => {
    // font size (as % of canvas width) that fills the box with this text
    const [, , w, h] = p.rect;
    const len = Math.max(4, (p.content || "").length);
    const area = w * 100 * (h * 100 * k);
    return Math.min(h * 100 * k * 0.8, Math.sqrt(area / (len * 0.62)));
  };
  return (
    <div className="plan-map" style={{ aspectRatio: `1 / ${k}` }}>
      {pieces.filter((p) => !p.removed).map((p) => {
        const [x, y, w, h] = p.rect;
        const box = { left: `${x * 100}%`, top: `${y * 100}%`, width: `${w * 100}%`, height: `${h * 100}%` };
        const on = hover === p.i ? " on" : "";
        const events = { onMouseEnter: () => onHover(p.i), onMouseLeave: () => onHover(null) };
        if (p.kind === "shape" && p.style?.chart) {
          return (
            <div key={p.i} className={`map-piece shape map-chart${on}`} style={{ ...box, color: p.style.chart.color }} {...events}>
              {chartLabel(p.style.chart)}
            </div>
          );
        }
        if (p.kind === "shape") {
          const r = p.style?.shape === "pill" || p.style?.shape === "circle" ? "999px" : `${Math.min(24, p.style?.radius || 4)}px`;
          return <div key={p.i} className={`map-piece shape${on}`} style={{ ...box, background: p.style?.fill || "#ddd", borderRadius: r }} {...events} />;
        }
        if (p.kind === "image") {
          return (
            <div key={p.i} className={`map-piece image${on}`} style={box} {...events}>
              <img src={api.refUrl(brandId, p.asset_id)} alt={p.role} />
            </div>
          );
        }
        return (
          <FitText key={p.i} className={`map-piece text${on}`} {...events} text={p.content} start={fontFor(p)}
                   style={{ ...box, color: p.style?.color === "none" ? "transparent" : p.style?.color || "#111",
                            WebkitTextStroke: p.style?.stroke ? `1px ${p.style.stroke}` : undefined,
                            background: p.style?.highlight || undefined, fontWeight: p.style?.weight || 600,
                            textTransform: { upper: "uppercase", lower: "lowercase", title: "capitalize" }[p.style?.case] || "none",
                            letterSpacing: p.style?.tracking ? `${p.style.tracking}em` : undefined,
                            transform: p.style?.rotation ? `rotate(${p.style.rotation}deg)` : undefined,
                            textAlign: p.style?.align || "left" }} />
        );
      })}
    </div>
  );
}

function VariantPlan({ k, plan, ratio, edit, assets, brandId, locked, onChange }) {
  const [hover, setHover] = useState(null);
  const elements = useMemo(() => assets.filter((a) => a.cls === "element" || a.kind === "logo"), [assets]);
  const name = (id) => assets.find((a) => a.id === id)?.name || id;
  const value = (field) => edit[field] ?? plan[field] ?? "";
  const setField = (field) => (e) => onChange((x) => ({ ...x, [field]: e.target.value }));
  const setLanguage = (key) => (e) =>
    onChange((x) => ({ ...x, design_language: { ...(x.design_language || {}), [key]: e.target.value } }));
  const setText = (i) => (e) => onChange((x) => ({ ...x, texts: { ...(x.texts || {}), [i]: e.target.value } }));
  const setAsset = (i) => (e) => onChange((x) => ({ ...x, assets: { ...(x.assets || {}), [i]: e.target.value } }));

  // the plan as it will be made: the user's edits applied on top
  const pieces = plan.placements.map((p, i) => {
    const asset = edit.assets?.[i];
    return {
      ...p, i,
      content: edit.texts?.[i] ?? p.content,
      asset_id: asset === undefined ? p.asset_id : asset,
      removed: p.kind === "image" && asset === "",
    };
  });
  const language = { ...(plan.design_language || {}), ...(edit.design_language || {}) };
  const colours = plan.palette_roles?.length ? plan.palette_roles : (plan.palette || []).map((hex) => ({ hex, use: "" }));
  const row = (p) => ({ className: `plan-piece${hover === p.i ? " on" : ""}`, onMouseEnter: () => setHover(p.i), onMouseLeave: () => setHover(null) });

  return (
    <fieldset className="plan-card" disabled={locked}>
      <legend>Variant {k + 1}</legend>
      <div className="plan-cols">
        <div className="plan-left">
          <LayoutMap pieces={pieces} ratio={ratio} brandId={brandId} hover={hover} onHover={setHover} />
          <div className="plan-map-note">Layout to scale ({ratio}). The background is painted behind it.</div>
          {!!colours.length && (
            <div className="plan-block">
              <div className="plan-section">Colours</div>
              {colours.map((c) => (
                <div key={c.hex} className="plan-colour"><Swatch hex={c.hex} /><code>{c.hex}</code><span>{c.use}</span></div>
              ))}
            </div>
          )}
        </div>
        <div className="plan-right">
          <input className="plan-name" value={value("name")} onChange={setField("name")} aria-label="concept name" />
          {plan.idea && <p className="plan-idea">{plan.idea}</p>}
          {expressivenessLine(plan.expressiveness) && (
            <p className="plan-expressiveness">{expressivenessLine(plan.expressiveness)}</p>
          )}
          <dl className="plan-facts">
            {plan.insight && (<><dt>Insight</dt><dd>{plan.insight}</dd></>)}
            {plan.focal && (<><dt>Focal point</dt><dd>{plan.focal}</dd></>)}
            {plan.trend && (<><dt>Style</dt><dd>{plan.trend}</dd></>)}
            {plan.inspiration && (<><dt>Borrows from</dt><dd>{plan.inspiration}</dd></>)}
          </dl>

          <label className="plan-block">
            <span className="plan-section">The finished image</span>
            <textarea rows={rows(value("image_plan"))} value={value("image_plan")} onChange={setField("image_plan")} />
          </label>

          {DESIGN_LANGUAGE.some(([key]) => language[key]) && (
            <div className="plan-block">
              <div className="plan-section">Design language</div>
              {DESIGN_LANGUAGE.map(([key, label]) => (
                <label key={key} className="plan-field">
                  <span>{label}</span>
                  <textarea rows={rows(language[key] || "", 80)} value={language[key] || ""} onChange={setLanguage(key)} />
                </label>
              ))}
            </div>
          )}

          <label className="plan-block">
            <span className="plan-section">Composition{plan.copy_zone ? ` · copy sits ${plan.copy_zone}` : ""}</span>
            <textarea rows={rows(value("composition"))} value={value("composition")} onChange={setField("composition")}
                      placeholder="How the pieces are arranged" />
          </label>

          <div className="plan-block">
            <div className="plan-section">Text</div>
            {pieces.filter((p) => p.kind === "text").map((p) => (
              <div key={p.i} {...row(p)}>
                <label className="plan-text">
                  <span>{roleLabel(p.role)}</span>
                  <textarea rows={Math.max(1, (p.content || "").split("\n").length)} value={p.content} onChange={setText(p.i)} />
                </label>
                <div className="plan-meta">
                  <Swatch hex={p.style?.color} />
                  {[p.style?.font, p.style?.weight, p.style?.align, p.style?.color, treatments(p.style), where(p.rect)].filter(Boolean).join(" · ")}
                </div>
                {p.why && <div className="plan-why">{p.why}</div>}
              </div>
            ))}
          </div>

          <div className="plan-block">
            <div className="plan-section">Brand assets</div>
            {pieces.filter((p) => p.kind === "image").map((p) => (
              <div key={p.i} {...row(p)}>
                <div className={`plan-asset${p.removed ? " removed" : ""}`}>
                  {p.removed ? <div className="plan-asset-gone">removed</div> : <img src={api.refUrl(brandId, p.asset_id)} alt={name(p.asset_id)} />}
                  <div className="plan-asset-info">
                    <select value={p.removed ? "" : p.asset_id} onChange={setAsset(p.i)} aria-label={`${p.role} asset`}>
                      <option value="">— remove —</option>
                      {elements.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
                      {!elements.some((a) => a.id === plan.placements[p.i].asset_id) && (
                        <option value={plan.placements[p.i].asset_id}>{name(plan.placements[p.i].asset_id)}</option>
                      )}
                    </select>
                    <div className="plan-meta">{roleLabel(p.role)} · {where(p.rect)}</div>
                    {p.style?.stage && <div className="plan-meta">sits {p.style.stage}</div>}
                    {p.why && <div className="plan-why">{p.why}</div>}
                  </div>
                </div>
              </div>
            ))}
            {!pieces.some((p) => p.kind === "image") && <span className="plan-none">No brand assets: painted scene only.</span>}
          </div>

          {pieces.some((p) => p.kind === "shape") && (
            <div className="plan-block">
              <div className="plan-section">Shapes</div>
              {pieces.filter((p) => p.kind === "shape").map((p) => (
                <div key={p.i} {...row(p)}>
                  <div className="plan-meta">
                    <Swatch hex={p.style?.fill} />
                    {[roleLabel(p.role), p.style?.chart ? chartLabel(p.style.chart) : p.style?.shape, p.style?.fill, where(p.rect)].filter(Boolean).join(" · ")}
                  </div>
                  {p.why && <div className="plan-why">{p.why}</div>}
                </div>
              ))}
            </div>
          )}

          <label className="plan-block">
            <span className="plan-section">Background scene (what the painter is asked for)</span>
            <textarea rows={rows(value("bg_prompt"))} value={value("bg_prompt")} onChange={setField("bg_prompt")} />
          </label>
        </div>
      </div>
    </fieldset>
  );
}
