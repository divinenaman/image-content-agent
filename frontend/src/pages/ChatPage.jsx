import React, { Suspense, lazy, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, fileUrl } from "../api";
import { zoomProps } from "../lib/zoom";
import AutofixButton from "../components/AutofixButton";
import ProposalCard from "../components/ProposalCard";
import ChatComposer from "../components/ChatComposer";
import QuestionCard from "../components/QuestionCard";
import AssetResults from "../components/AssetResults";
import { assetResults } from "../lib/curation";
import useTypesets from "../lib/useTypesets";
import { chatSignature } from "../lib/chatPoll";
import { variantForDraft } from "../lib/draft";
import { groupSteps } from "../lib/groupSteps";
import { awaitingReply } from "../lib/chatThinking.js";
import { clock } from "../lib/elapsed";
import useNow from "../lib/useNow";
import Working from "../components/Working";

const CanvasEditor = lazy(() => import("../components/CanvasEditor"));

const POLL_MS = 1500;
const MANIFEST_RETRIES = 6; // "manifest not ready" right after a run: back off 1s, 2s, 4s… (capped)
const NEAR_BOTTOM_PX = 160;

/** Brand chat: one conversation to ingest, generate and edit. */
export default function ChatPage() {
  const { brandId, chatId } = useParams();
  const navigate = useNavigate();
  const [chats, setChats] = useState([]);
  const [messages, setMessages] = useState([]);
  const [context, setContext] = useState({});
  const [error, setError] = useState("");
  const total = useRef(0);

  const refreshList = useCallback(
    () => api.chats(brandId).then(setChats).catch((e) => setError(`could not list chats: ${e.message || e}`)),
    [brandId]
  );

  // land on the latest chat (or a new one)
  useEffect(() => {
    if (chatId) return;
    api.chats(brandId)
      .then((list) => (list.length ? list[0] : api.newChat(brandId)))
      .then((c) => navigate(`/b/${brandId}/chat/${c.id}`, { replace: true }))
      .catch((e) => setError(String(e.message || e)));
  }, [brandId, chatId, navigate]);

  useEffect(() => {
    refreshList();
  }, [refreshList, chatId]);

  // poll the thread for new messages (pipeline steps arrive on their own)
  useEffect(() => {
    if (!chatId) return undefined;
    setMessages([]);
    setContext({});
    setError("");
    let alive = true;
    let inFlight = false; // one request at a time: a slow old tick never lands over a newer one
    let last = "";
    // the whole thread each tick: finished runs patch earlier cards (draft, pick, images, plan)
    const tick = () => {
      if (inFlight) return;
      inFlight = true;
      api.chat(brandId, chatId, 0)
        .then((c) => {
          if (!alive) return;
          setError("");
          const sig = chatSignature(c);
          if (sig === last) return;
          last = sig;
          setMessages(c.messages);
          setContext(c.context || {});
        })
        .catch((e) => alive && setError(String(e.message || e)))
        .finally(() => {
          inFlight = false;
        });
    };
    tick();
    const t = setInterval(tick, POLL_MS);
    return () => {
      alive = false;
      clearInterval(t);
    };
  }, [brandId, chatId]);

  const newChat = () =>
    api.newChat(brandId)
      .then((c) => navigate(`/b/${brandId}/chat/${c.id}`))
      .catch((e) => setError(`could not start a chat: ${e.message || e}`));

  const onFocus = useCallback(
    (jobId, draft) =>
      api.chatFocus(brandId, chatId, jobId, draft)
        .then(() => setContext((c) => ({ ...c, job_id: jobId, draft })))
        .catch((e) => setError(`could not focus ${draft}: ${e.message || e}`)),
    [brandId, chatId]
  );

  const pins = context.pins || [];
  const setPins = (next) => setContext((c) => ({ ...c, pins: Array.isArray(next) ? next : [] }));
  const unpin = useCallback((id) => api.unpinAsset(brandId, chatId, id).then((r) => setPins(r.pins)), [brandId, chatId]);
  const togglePin = useCallback(
    (asset, pinned) => (pinned ? unpin(asset.id) : api.pinAsset(brandId, chatId, asset.id).then((r) => setPins(r.pins))),
    [brandId, chatId, unpin]
  );

  return (
    <div className="chat-shell">
      <aside className="chat-side">
        <div className="chat-brand">{brandId}</div>
        <BrandTypeset brandId={brandId} />
        <button className="chat-new" onClick={newChat}>+ New chat</button>
        <nav className="chat-list">
          {chats.map((c) => (
            <Link key={c.id} to={`/b/${brandId}/chat/${c.id}`} className={c.id === chatId ? "on" : ""}>
              {c.title || "New chat"}
            </Link>
          ))}
        </nav>
        <Link className="chat-classic" to={`/b/${brandId}`}>Classic studio →</Link>
      </aside>
      <section className="chat-main">
        <Thread key={`thread-${chatId}`} messages={messages} context={context} onFocus={onFocus} onTogglePin={togglePin} />
        {error && <div className="chat-error" role="alert">{error}</div>}
        {chatId && (
          <ChatComposer key={`composer-${chatId}`} brandId={brandId} chatId={chatId} empty={!messages.length} onSent={refreshList}
                        focused={context.draft} pendingRefs={context.pending_refs || []} pins={pins} onUnpin={unpin} />
        )}
      </section>
    </div>
  );
}

/** The brand's default typography; each proposal can still pick another. */
function BrandTypeset({ brandId }) {
  const typesets = useTypesets();
  const [value, setValue] = useState("");
  const [error, setError] = useState("");
  useEffect(() => {
    api.brand(brandId).then((b) => setValue(b.typeset || "brand")).catch(() => setValue("brand"));
  }, [brandId]);
  const change = (next) => {
    setValue(next);
    setError("");
    api.setBrandTypeset(brandId, next).catch((e) => setError(e instanceof Error ? e.message : "not saved"));
  };
  return (
    <label className="chat-typeset">
      Typography
      <select value={value} onChange={(e) => change(e.target.value)}>
        {typesets.map((t) => <option key={t.id} value={t.id} title={t.about}>{t.label}</option>)}
      </select>
      {error && <span className="chat-error">{error}</span>}
    </label>
  );
}

function Thread({ messages, context = {}, onFocus, onTogglePin }) {
  const { brandId, chatId } = useParams();
  const end = useRef(null);
  const nearBottom = useRef(true);
  // one canvas editor open at a time: { card, draft } or null
  const [open, setOpen] = useState(null);
  const openRef = useRef(null);
  openRef.current = open;
  const dirty = useRef(false);
  const setDirty = useCallback((d) => {
    dirty.current = d;
  }, []);
  /** @returns {boolean} false when the reader kept their unsaved edits */
  const openEditor = useCallback((next) => {
    if (dirty.current && !window.confirm("Discard unsaved layer edits?")) return false;
    dirty.current = false;
    setOpen(next);
    return true;
  }, []);
  const onScroll = (e) => {
    const el = e.currentTarget;
    nearBottom.current = el.scrollHeight - el.scrollTop - el.clientHeight < NEAR_BOTTOM_PX;
  };
  useEffect(() => {
    // follow new messages only when the reader is already at the bottom; braces
    // matter: scrollIntoView returns a Promise in newer browsers, and React
    // would call a returned value as the effect's clean-up
    if (nearBottom.current) end.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages.length]);
  const shown = useMemo(() => groupSteps(messages), [messages]);
  // the design being edited opens its layers
  const current = [...shown].reverse().find((m) => m.draft && m.draft === context.draft && m.job_id === context.job_id);
  const currentId = current?.id;
  const currentDraft = current?.draft;
  useEffect(() => {
    // an editor already showing this draft (e.g. in its run cell) stays put
    if (currentId && openRef.current?.draft !== currentDraft) openEditor({ card: currentId, draft: currentDraft });
  }, [currentId, currentDraft, openEditor]);
  const thinking = awaitingReply(messages);
  return (
    <div className="chat-thread" onScroll={onScroll}>
      <div className="chat-col">
        {!messages.length && (
          <div className="chat-hello">
            <h2>What should we make?</h2>
            <p>Describe a flyer, ad or infographic. Drop brand files with the clip to add them to the kit.</p>
          </div>
        )}
        {shown.map((m) =>
          m.kind === "proposal" ? (
            <ProposalCard key={m.id} m={m} brandId={brandId} chatId={chatId} />
          ) : m.kind === "question" ? (
            <QuestionCard key={m.id} m={m} brandId={brandId} chatId={chatId} />
          ) : m.role === "run" ? (
            <RunCard key={m.id} run={m} context={context} onFocus={onFocus}
                     openDraft={open?.card === m.id ? open.draft : null}
                     setOpenDraft={(d) => openEditor(d ? { card: m.id, draft: d } : null)} onDirtyChange={setDirty} />
          ) : (
            <Message key={m.id} m={m} open={open?.card === m.id} pins={context.pins || []} onTogglePin={onTogglePin}
                     setOpen={(o) => openEditor(o ? { card: m.id, draft: m.draft } : null)} onDirtyChange={setDirty}
                     focused={!!m.draft && m.draft === context.draft && m.job_id === context.job_id} onFocus={onFocus} />
          )
        )}
        {thinking && <Working className="chat-thinking" label="Thinking" since={messages[messages.length - 1]?.ts} />}
        <div ref={end} />
      </div>
    </div>
  );
}

/** The layered result inside the chat: background and every piece separate,
 *  editable, exportable (flat PNG, background alone, layers manifest). */
function InlineEditor({ brandId, jobId, draft, onFocus, onDirtyChange }) {
  const [shownDraft, setShownDraft] = useState(draft);
  const [job, setJob] = useState(null);
  const [manifest, setManifest] = useState(null);
  const [err, setErr] = useState("");
  useEffect(() => {
    let alive = true;
    let timer = null;
    setManifest(null);
    setErr("");
    const load = (attempt) =>
      Promise.all([api.job(brandId, jobId), api.manifest(brandId, jobId, shownDraft)])
        .then(([j, m]) => {
          if (!alive) return;
          setJob(j);
          setManifest(m);
        })
        .catch((e) => {
          if (!alive) return;
          if (e?.status === 404 && attempt < MANIFEST_RETRIES) {
            setErr("Layers not ready yet — retrying…");
            timer = setTimeout(() => load(attempt + 1), Math.min(1000 * 2 ** attempt, 8000));
            return;
          }
          setErr(String(e.message || e));
        });
    load(0);
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [brandId, jobId, shownDraft]);
  const onSaved = useCallback(
    (next) => {
      if (!next) return;
      setShownDraft(next);
      onFocus?.(jobId, next);
    },
    [jobId, onFocus]
  );
  const layers = manifest?.layers || [];
  const bg = layers.find((l) => l.role === "background" || l.role === "design");
  const pieces = layers.filter((l) => l !== bg);
  return (
    <div className="inline-editor">
      <div className="inline-bar">
        <span>
          {manifest ? `${pieces.length} live layers on a separate background${shownDraft !== draft ? ` · saved as ${shownDraft}` : ""}` : err || "Loading layers…"}
        </span>
        {bg?.src && (
          <a href={fileUrl(bg.src)} download={`${shownDraft}-background.png`} className="step-open">Background PNG</a>
        )}
      </div>
      {manifest && (
        <div className="inline-canvas">
          <Suspense fallback={<div className="inline-bar">Loading editor…</div>}>
            <CanvasEditor key={shownDraft} job={job} manifest={manifest} variantId={variantForDraft(job, shownDraft, manifest)}
                          brandId={brandId} draft={shownDraft} onSaved={onSaved} onDirtyChange={onDirtyChange} />
          </Suspense>
        </div>
      )}
    </div>
  );
}

// the three steps under each final image, in the order they are made
const STEP_SLOTS = [
  ["assets", "brand assets", "The brand elements picked for this concept."],
  ["layout", "layout", "The design set on the grid: real text, assets and shapes, before any painting."],
  ["background", "background", "The painted background on its own: a separate layer, every piece sits on top of it."],
];

// the steps in the order this variant was made: background-first paints the
// scene before the layout is set on it; layout-first does the reverse
function stepsFor(trajectory, images = []) {
  const [assets, layout, background] = STEP_SLOTS;
  if (trajectory === "bg") return [assets, background, layout];
  // the guide shows only when the image model got one instead of the layout
  return images.some((x) => x.slot === "guide") ? [assets, layout, GUIDE_SLOT, background] : [assets, layout, background];
}

const GUIDE_SLOT = ["guide", "painter's guide", "what the image model saw: soft hazes where copy goes, shadows where art rests"];

/** The creative plan behind one variant: the story, the strategy, the colours. */
function PlanNote({ plan }) {
  if (!plan?.image_plan) return null;
  return (
    <details className="run-plan">
      <summary>plan</summary>
      {plan.insight && <p><b>insight</b> {plan.insight}</p>}
      {plan.trend && <p><b>style</b> {plan.trend}</p>}
      <p>{plan.image_plan}</p>
      {!!plan.palette?.length && (
        <div className="swatches">{plan.palette.map((c) => <span key={c} title={c} style={{ background: c }} />)}</div>
      )}
    </details>
  );
}

/** The exact prompt the image model got for this variant's background. */
function PromptNote({ prompt }) {
  const [copied, setCopied] = useState(false);
  if (!prompt) return null;
  const copy = async (e) => {
    e.preventDefault();
    try {
      await navigator.clipboard.writeText(prompt);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch (err) {
      console.warn("copy failed", err);
    }
  };
  return (
    <details className="run-plan run-prompt">
      <summary>
        painter prompt
        <button type="button" className="prompt-copy" onClick={copy}>{copied ? "copied" : "copy"}</button>
      </summary>
      <pre>{prompt}</pre>
    </details>
  );
}

/** One cell per run: every variant of a job side by side — the final image
 *  large (winner tagged in its corner), the steps that made it small beneath,
 *  and Edit opening that variant's layers inside the same cell. */
function RunCard({ run, context, onFocus, openDraft, setOpenDraft, onDirtyChange }) {
  const { brandId, chatId } = useParams();
  const live = run.variants.some((v) => !v.draft && v.status !== "failed");
  const now = useNow(live);
  const started = Math.min(...run.variants.map((v) => v.ts || Infinity));
  const focused = context.job_id === run.job_id ? context.draft : null;
  return (
    <div className={`msg step run${openDraft ? " wide" : ""}`}>
      <div className="step-head">
        <span className="step-kind">{run.variants.length} variant{run.variants.length > 1 ? "s" : ""}</span>
        {live && Number.isFinite(started) && <span className="run-clock">{clock(now / 1000 - started)}</span>}
        {!!(run.notes?.length || run.variants[0]?.notes?.length) && (
          <details className="step-notes inline">
            <summary>concepts</summary>
            <ul>{(run.notes?.length ? run.notes : run.variants[0].notes).map((n, i) => <li key={i}>{n}</li>)}</ul>
          </details>
        )}
      </div>
      <div className="run-grid">
        {run.variants.map((v) => (
          <div key={v.id} className={`run-col${focused === v.draft ? " on" : ""}`}>
            <div className="run-final">
              {v.final ? (
                <img src={fileUrl(v.final)} alt={v.text} {...zoomProps(fileUrl(v.final), `${v.variant} · ${v.text}`)} />
              ) : (
                <div className={`slot-wait big${v.status === "failed" ? " failed" : ""}`}>
                  <span>{v.status === "failed" ? "this variant failed" : `${v.status || "planning"}…`}</span>
                </div>
              )}
              {v.pick && <span className="corner-tag">★ winner</span>}
              {focused === v.draft && <span className="corner-tag editing">editing</span>}
            </div>
            <div className="run-title">
              <b>{v.variant}</b> {v.text}
              {v.trajectory && <span className={`traj ${v.trajectory}`}>{v.trajectory === "bg" ? "background-first" : "layout-first"}</span>}
            </div>
            <PlanNote plan={v.plan} />
            <PromptNote prompt={v.fill_prompt} />
            <div className="run-steps">
              {stepsFor(v.trajectory, v.images).map(([slot, label, help]) => {
                let im = (v.images || []).find((x) => x.slot === slot || x.caption === label);
                if (!im && slot === "background" && v.final) {
                  // cards from before this slot existed: the layer sits next to the final
                  im = { path: v.final.replace(/_design\.png$/, "_bg.png") };
                }
                return (
                  <figure key={slot} title={help}>
                    {im ? (
                      <img src={fileUrl(im.path)} alt={label} {...zoomProps(fileUrl(im.path), `${v.variant} · ${label} — ${help}`)} />
                    ) : (
                      <div className="slot-wait" />
                    )}
                    <figcaption>{label}</figcaption>
                  </figure>
                );
              })}
            </div>
            {v.draft ? (
              <div className="run-actions">
                <button className={`run-edit${openDraft === v.draft ? " on" : ""}`}
                        onClick={() => {
                          const opening = openDraft !== v.draft;
                          if (setOpenDraft(opening ? v.draft : null) && opening) onFocus(run.job_id, v.draft);
                        }}>
                  {openDraft === v.draft ? "Close editor" : "Edit layers"}
                </button>
                <AutofixButton brandId={brandId} jobId={run.job_id} draft={v.draft} chatId={chatId} />
              </div>
            ) : (
              <Working className="run-wait" label={v.status === "ready" ? v.wait || "finishing" : v.status || "planning"} />
            )}
          </div>
        ))}
      </div>
      {openDraft && <InlineEditor key={openDraft} brandId={brandId} jobId={run.job_id} draft={openDraft} onFocus={onFocus} onDirtyChange={onDirtyChange} />}
    </div>
  );
}

function Message({ m, open = false, setOpen, onDirtyChange, focused = false, onFocus, pins = [], onTogglePin }) {
  const { brandId, chatId } = useParams();
  const found = assetResults(m);
  if (m.role === "user") return <div className="msg user">{m.text}</div>;
  if (m.role === "assistant") return <div className="msg bot"><Markdown text={m.text} /></div>;
  return (
    <div className={`msg step${open ? " wide" : ""}`}>
      <div className="step-head">
        <span className="step-kind">
          {m.step}
          {m.pick && <span className="badge pick">★ pick</span>}
          {focused && <span className="badge editing">editing</span>}
        </span>
        <span className="step-actions">
          {m.draft && !focused && onFocus && (
            <button className="step-focus" onClick={() => onFocus(m.job_id, m.draft)}>Edit this one</button>
          )}
          {m.draft && m.job_id && (
            <AutofixButton brandId={brandId} jobId={m.job_id} draft={m.draft} chatId={chatId} className="step-focus" />
          )}
          {m.draft && (
            <button className="step-layers" onClick={() => setOpen(!open)}>
              {open ? "Hide layers" : "Layers & export"}
            </button>
          )}
          {m.editor && <Link to={m.editor} className="step-open">Full editor →</Link>}
        </span>
      </div>
      {m.text && <div className="step-text">{m.text}</div>}
      {found.length > 0 && onTogglePin ? (
        <AssetResults assets={found} pins={pins} onTogglePin={onTogglePin} />
      ) : !!m.images?.length && (
        <div className="step-imgs">
          {m.images.map((im) => (
            <figure key={im.path}>
              <img src={fileUrl(im.path)} alt={im.caption} loading="lazy" {...zoomProps(fileUrl(im.path), im.caption)} />
              <figcaption>{im.caption}</figcaption>
            </figure>
          ))}
        </div>
      )}
      {open && m.draft && <InlineEditor key={m.draft} brandId={brandId} jobId={m.job_id} draft={m.draft} onFocus={onFocus} onDirtyChange={onDirtyChange} />}
      {!!m.notes?.length && (
        <details className="step-notes">
          <summary>details</summary>
          <ul>{m.notes.map((n, i) => <li key={i}>{n}</li>)}</ul>
        </details>
      )}
    </div>
  );
}

/** Bold and bullet lists from the model's markdown, as React nodes (never raw HTML). */
function Markdown({ text }) {
  const inline = (s, k) =>
    s.split(/(\*\*[^*]+\*\*)/g).map((part, i) =>
      part.startsWith("**") && part.endsWith("**") ? <b key={`${k}-${i}`}>{part.slice(2, -2)}</b> : part
    );
  const blocks = [];
  let list = null;
  (text || "").split("\n").forEach((line, i) => {
    const bullet = line.match(/^\s*(?:[-*•]|\d+\.)\s+(.*)$/);
    if (bullet) {
      list = list || [];
      list.push(<li key={i}>{inline(bullet[1], i)}</li>);
      return;
    }
    if (list) {
      blocks.push(<ul key={`ul-${i}`}>{list}</ul>);
      list = null;
    }
    if (line.trim()) blocks.push(<p key={i}>{inline(line.replace(/^#+\s*/, ""), i)}</p>);
  });
  if (list) blocks.push(<ul key="ul-end">{list}</ul>);
  return <>{blocks}</>;
}
