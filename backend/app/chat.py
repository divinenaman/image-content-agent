"""Brand chat: one conversation drives ingest, generation and edits.

A chat is a JSON thread under workspace/brands/<brand>/chats/<id>.json. Each
message is one of
  user       — what the person typed (and what they uploaded)
  assistant  — the agent's reply
  step       — a pipeline step with images (selected assets, wireframe, fill
               reference, painted background, designs, refined edits)

The agent (NVIDIA NIM, OpenAI-compatible tool calling via llm.chat_agent) has
the tools propose_design, edit, find_assets and brand_info, plus ask_user,
curate_assets and pin_asset (chat_tools.py). Nothing is made without the
user's say-so:

  propose_design → a proposal card (brief, number of variants, aspect ratio)
  approve        → curation (shortlist + gaps, chat_curation.py), then the
                   creative director plans each variant (no painting)
  plan card      → the user reads and edits each plan (copy, scene, assets)
  generate       → the pipeline paints and composes exactly those plans

Planning, generation and edits run in the background; watchers turn the job's
trail and drafts into step messages as they land.

The agent keeps one conversation per chat (chat_context.py): its stored
message array plus what happened since its last reply.
"""
from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from datetime import date
from pathlib import Path

from . import chat_tools, config, store
from .fsutil import atomic_write_text

log = logging.getLogger("crux.chat")

_locks: dict[str, threading.Lock] = {}
POLL_S = 2.0
WATCH_LIMIT_S = 60 * 60  # a stuck job never keeps a watcher alive forever

STAGE_TITLE = {
    "brief": "Concepts planned",
    "contact": "Selected brand assets",
    "layout": "Layout set on the grid",
    "compose": "Painted and composed",
    "select": "Winner picked",
    "manifest": "Editable canvas ready",
}
# the composed design is shown with its intermediates; the winner in the finals
SKIP_STAGES = {"compose", "select"}


# ── storage ────────────────────────────────────────────────────────────────
def _dir(brand_id: str) -> Path:
    """The brand's chat folder (read-only: writes create it)."""
    return config.brand_path(brand_id) / "chats"


def _lock(key: str) -> threading.Lock:
    return _locks.setdefault(key, threading.Lock())


def _path(brand_id: str, chat_id: str) -> Path:
    safe = "".join(c for c in chat_id if c.isalnum() or c in "-_")
    return _dir(brand_id) / f"{safe}.json"


def create_chat(brand_id: str, title: str = "") -> dict:
    chat = {"id": uuid.uuid4().hex[:10], "brand_id": brand_id, "title": title or "New chat",
            "created": time.time(), "context": {}, "messages": []}
    atomic_write_text(_path(brand_id, chat["id"]), json.dumps(chat, indent=1))
    return chat


def load_chat(brand_id: str, chat_id: str) -> dict | None:
    p = _path(brand_id, chat_id)
    return json.loads(p.read_text()) if p.exists() else None


def list_chats(brand_id: str) -> list[dict]:
    out = []
    d = _dir(brand_id)
    for p in sorted(d.glob("*.json") if d.exists() else [], key=lambda p: p.stat().st_mtime, reverse=True):
        c = json.loads(p.read_text())
        out.append({"id": c["id"], "title": c.get("title", ""), "created": c.get("created", 0), "messages": len(c["messages"])})
    return out


def _update(brand_id: str, chat_id: str, fn) -> dict:
    with _lock(f"{brand_id}/{chat_id}"):
        chat = load_chat(brand_id, chat_id)
        if chat is None:
            raise KeyError(chat_id)
        fn(chat)
        atomic_write_text(_path(brand_id, chat_id), json.dumps(chat, indent=1))
        return chat


def post(brand_id: str, chat_id: str, role: str, text: str = "", images: list[dict] | None = None, **extra) -> dict:
    """Append a message; images are [{path, caption}] (workspace paths)."""
    from . import chat_context

    msg = {"id": uuid.uuid4().hex[:8], "role": role, "text": text, "images": images or [], "ts": time.time(), **extra}
    if chat_context.by_agent():
        msg["by_agent"] = True  # already in the agent's own message log

    def add(chat):
        chat["messages"].append(msg)
        if role == "user" and chat.get("title") in ("", "New chat") and text:
            chat["title"] = text[:60]

    _update(brand_id, chat_id, add)
    return msg


def set_context(brand_id: str, chat_id: str, **kv) -> None:
    _update(brand_id, chat_id, lambda c: c.setdefault("context", {}).update(kv))


# ── style references: images the user gives for the next design ────────────
MAX_REFS = 4  # pending at once; the newest are kept
REF_EXTS = (".png", ".jpg", ".jpeg", ".webp")


def refs_dir(brand_id: str, chat_id: str) -> Path:
    """Where the chat's style references live (never in the brand catalog)."""
    return _dir(brand_id) / "refs" / _path(brand_id, chat_id).stem


def _inside(path: str, folder: Path) -> bool:
    try:
        return Path(path).resolve().is_relative_to(folder.resolve())
    except (OSError, ValueError):
        return False


def add_references(brand_id: str, chat_id: str, refs: list[dict]) -> list[dict]:
    """Record saved reference files ({id, path, name}) as pending for the next
    design; only the newest MAX_REFS stay (older files are deleted). Returns
    the pending list."""
    folder = refs_dir(brand_id, chat_id)
    dropped: list[dict] = []
    pending: list[dict] = []

    def apply(chat):
        ctx = chat.setdefault("context", {})
        merged = [*ctx.get("pending_refs", []), *refs]
        dropped.extend(merged[:-MAX_REFS])
        ctx["pending_refs"] = merged[-MAX_REFS:]
        pending.extend(ctx["pending_refs"])

    _update(brand_id, chat_id, apply)
    for r in dropped:
        if _inside(r.get("path", ""), folder):
            Path(r["path"]).unlink(missing_ok=True)
    names = ", ".join(r["name"] for r in refs)[:200]
    post(brand_id, chat_id, "user", f"Style reference{'s' if len(refs) > 1 else ''} for the next design: {names}",
         [{"path": r["path"], "caption": r["name"]} for r in refs], note=True)  # not a question: no reply comes
    return pending


def remove_reference(brand_id: str, chat_id: str, ref_id: str) -> bool:
    """Drop one pending reference (its file too); False when it is not pending."""
    gone: list[dict] = []

    def apply(chat):
        ctx = chat.setdefault("context", {})
        refs = ctx.get("pending_refs", [])
        gone.extend(r for r in refs if r.get("id") == ref_id)
        ctx["pending_refs"] = [r for r in refs if r.get("id") != ref_id]

    _update(brand_id, chat_id, apply)
    for r in gone:
        if _inside(r.get("path", ""), refs_dir(brand_id, chat_id)):
            Path(r["path"]).unlink(missing_ok=True)
    return bool(gone)


def _take_references(brand_id: str, chat_id: str) -> list[str]:
    """The pending reference paths, now used (cleared from the composer)."""
    taken: list[str] = []

    def apply(chat):
        ctx = chat.setdefault("context", {})
        taken.extend(r["path"] for r in ctx.get("pending_refs", []) if r.get("path"))
        ctx["pending_refs"] = []

    _update(brand_id, chat_id, apply)
    folder = refs_dir(brand_id, chat_id)
    return [p for p in taken if _inside(p, folder)]


def _restore_references(brand_id: str, chat_id: str, paths: list[str]) -> None:
    """A plan that failed gives its references back to pending (ahead of any
    added since), so the retry uses them. Names come from the upload message."""
    folder = refs_dir(brand_id, chat_id)
    back = [p for p in paths if _inside(p, folder) and Path(p).exists()]
    if not back:
        return

    def apply(chat):
        ctx = chat.setdefault("context", {})
        names = {i.get("path"): i.get("caption") or "" for m in chat.get("messages", []) for i in m.get("images") or []}
        have = {r.get("path") for r in ctx.get("pending_refs", [])}
        again = [{"id": Path(p).stem, "path": p, "name": names.get(p) or Path(p).name} for p in back if p not in have]
        ctx["pending_refs"] = [*again, *ctx.get("pending_refs", [])][-MAX_REFS:]

    _update(brand_id, chat_id, apply)


def _describe_references(paths: list[str]) -> list[dict]:
    """Each reference as a design recipe the idea round pitches first."""
    from .brief.references import describe_reference

    out = []
    for p in paths:
        if not Path(p).exists():
            continue
        recipe = describe_reference(p)
        if recipe:
            out.append({**recipe, "id": f"u{len(out) + 1}", "user_reference": True})
    return out


# ── watchers: pipeline progress → step messages ───────────────────────────
def _img(path: str, caption: str) -> dict | None:
    return {"path": path, "caption": caption} if path and Path(path).exists() else None


# per variant, in the order the pipeline makes them: (slot, caption, file)
SLOTS = [
    ("assets", "brand assets", "{vid}_contact.png"),
    ("layout", "layout", "{vid}_layout.png"),
    ("guide", "painter's guide", "{vid}_bg_guide.png"),  # only for models that get a guide, not the layout
    ("background", "background", "{vid}_bg.png"),  # the separate painted layer behind the pieces
]
STATUS = {0: "planning", 1: "laying out", 2: "painting the background", 3: "composing"}
PLANNING = "planning the concepts"  # before the planner answers (the longest quiet step)


def variant_progress(folder: Path, full_id: str, variant=None) -> dict:
    """What exists so far for one variant: step images, the final (only once
    the variant is done — the composite is re-rendered until then) and a status."""
    images = [{"slot": slot, "path": str(folder / name.format(vid=full_id)), "caption": cap}
              for slot, cap, name in SLOTS if (folder / name.format(vid=full_id)).exists()]
    plan_file = folder / f"{full_id}_plan.json"
    if plan_file.exists():
        try:
            plan = json.loads(plan_file.read_text())
        except ValueError:
            plan = None
        if plan and plan.get("image_plan"):
            return {**_with_prompt(variant_progress_core(images, variant, folder, full_id), variant), "plan": plan}
    return _with_prompt(variant_progress_core(images, variant, folder, full_id), variant)


def _with_prompt(state: dict, variant) -> dict:
    """The exact prompt the image model got, once the painter has it."""
    prompt = getattr(variant, "fill_prompt", "") if variant is not None else ""
    return {**state, "fill_prompt": prompt} if prompt else state


def variant_progress_core(images: list, variant, folder: Path, full_id: str) -> dict:
    if variant is not None and variant.status == "failed":
        return {"images": images, "final": "", "status": "failed"}
    if variant is not None and variant.status == "done" and variant.image:
        done = {"images": images, "final": variant.image, "status": "ready", "trajectory": variant.trajectory}
        if variant.brief and variant.brief.copy.headline:  # the headline replaces the concept name
            done["text"] = variant.brief.copy.headline
        return done
    note = folder / f"{full_id}_stage.txt"
    stage = note.read_text().strip() if note.exists() else ""
    return {"images": images, "final": "", "status": stage or STATUS.get(len(images), "composing")}


def _patch_message(brand_id: str, chat_id: str, msg_id: str, **fields) -> None:
    def apply(chat):
        for m in chat["messages"]:
            if m["id"] == msg_id:
                m.update(fields)

    _update(brand_id, chat_id, apply)


def watch_job(brand_id: str, chat_id: str, job_id: str) -> None:
    """As soon as the concepts are planned, one card per variant appears with
    empty slots; each slot fills the moment its step lands (brand assets,
    layout, painter's guide, final), then a short summary once the run is done."""
    from .flow import variant_draft_id

    cards: dict[str, str] = {}  # full variant id -> message id
    shown: dict[str, dict] = {}
    named = False
    t0 = time.time()
    while time.time() - t0 < WATCH_LIMIT_S:
        job = store.load_job(brand_id, job_id)
        if job is None:
            return
        if not cards:  # the cell shows up at once, before the (slow) planning answers
            for i in range(max(1, job.n_variants)):
                full = f"{job.id}_v{i + 1}"
                m = post(brand_id, chat_id, "step", "", [], step=f"Variant {variant_draft_id(full)}",
                         variant=variant_draft_id(full), job_id=job_id, final="", status=PLANNING)
                cards[full] = m["id"]
        planned = [t for t in job.trail if t.stage == "brief" and t.notes]
        if planned and not named:
            named = True
            notes = planned[-1].notes
            for i, (full, mid) in enumerate(cards.items()):
                _patch_message(brand_id, chat_id, mid, text=notes[i].split(" [")[0] if i < len(notes) else "",
                               notes=notes[:6] if i == 0 else [])
        folder = store.job_dir(brand_id, job_id)
        by_id = {v.id: v for v in job.variants}
        for full, mid in cards.items():
            state = variant_progress(folder, full, by_id.get(full))
            if not named and state["status"] == "planning":
                state = {**state, "status": PLANNING}
            if state["status"] == "ready" and job.status not in ("done", "failed"):
                rest = len(job.variants) < len(cards) or any(v.status != "done" for v in job.variants)
                state = {**state, "wait": "waiting for the other variants" if rest else "judge picking the winner"}
            if state != shown.get(full):
                shown[full] = state
                _patch_message(brand_id, chat_id, mid, **state)
        if job.status in ("done", "failed"):
            _post_result(brand_id, chat_id, job)
            return
        time.sleep(POLL_S)


def _post_result(brand_id: str, chat_id: str, job) -> None:
    from .flow import ensure_variant_drafts, variant_draft_id

    if job.status == "failed":
        post(brand_id, chat_id, "assistant", f"That run failed: {job.error or 'unknown error'}.", job_id=job.id)
        return
    ensure_variant_drafts(brand_id, job.id)  # every variant editable, not only the pick
    pick = variant_draft_id(job.selected) if job.selected else "v1"
    n = len([v for v in job.variants if v.status == "done"])

    def mark(chat):
        for m in chat["messages"]:
            if m.get("job_id") == job.id and m.get("variant"):
                m["draft"] = m["variant"]  # its layers can open now
                m["pick"] = m["variant"] == pick

    _update(brand_id, chat_id, mark)
    post(brand_id, chat_id, "assistant",
         f"{n} variants ready, {pick} is my pick. I'm editing {pick} — tap “Edit layers” on any variant to switch to it, "
         "then tell me what to change.", job_id=job.id)
    set_context(brand_id, chat_id, job_id=job.id, draft=pick)


def focus(brand_id: str, chat_id: str, job_id: str, draft: str) -> None:
    """Make a variant (or refined draft) the one the next edit applies to."""
    from .flow import ensure_variant_drafts

    ensure_variant_drafts(brand_id, job_id)
    set_context(brand_id, chat_id, job_id=job_id, draft=draft)


def _watched(job, edit_id: str, known: set[str] | None):
    """The draft being watched: by id, or the first one not in `known`
    (an edit whose id the starter could not know in advance)."""
    edits = job.edits if job else []
    if edit_id:
        return next((e for e in edits if e.id == edit_id), None)
    return next((e for e in edits if e.id not in (known or set())), None)


def watch_edit(brand_id: str, chat_id: str, job_id: str, edit_id: str = "", known: set[str] | None = None) -> None:
    """Post the refined design when the watched edit is done, the failure when
    it fails; stop when the job is gone or no edit is running for it any more."""
    t0 = time.time()
    while time.time() - t0 < WATCH_LIMIT_S:
        job = store.load_job(brand_id, job_id)
        if job is None:
            return
        d = _watched(job, edit_id, known)
        if d is None and job.status != "editing":
            return  # the edit died before its draft existed; the starter reported it
        if d is not None and d.status in ("done", "failed"):
            _post_edit(brand_id, chat_id, job_id, d)
            return
        time.sleep(POLL_S)


def _post_edit(brand_id: str, chat_id: str, job_id: str, d) -> None:
    if d.status == "failed":
        post(brand_id, chat_id, "assistant", f"The edit failed: {'; '.join(d.notes)[:200]}", job_id=job_id)
        return
    imgs = [i for i in [_img(d.ref_image, "updated fill reference"), _img(d.image, f"refined · {d.id}")] if i]
    post(brand_id, chat_id, "step", d.instruction, imgs, step="Refined", notes=d.notes[:6], job_id=job_id,
         draft=d.id, editor=f"/b/{brand_id}/j/{job_id}/e/{d.id}")
    set_context(brand_id, chat_id, job_id=job_id, draft=d.id)


def watch_ingest(brand_id: str, chat_id: str, state_of) -> None:
    """state_of() -> the ingest state dict ({running, log, error, result})."""
    seen, t0 = 0, time.time()
    while time.time() - t0 < WATCH_LIMIT_S:
        st = state_of() or {}
        log = st.get("log", [])
        if len(log) > seen:
            post(brand_id, chat_id, "step", "\n".join(log[seen:])[-600:], step="Indexing brand kit")
            seen = len(log)
        if st and not st.get("running"):
            if st.get("error"):
                post(brand_id, chat_id, "assistant", f"Indexing failed: {st['error'][:200]}")
            else:
                assets = [a for a in store.load_catalog(brand_id)][-12:]
                imgs = [i for a in assets for i in [_img(a.png, f"{a.cls} · {a.name}")] if i]
                post(brand_id, chat_id, "step", f"{len(store.load_catalog(brand_id))} assets in the catalog.", imgs,
                     step="Brand kit ready")
            return
        time.sleep(POLL_S)


# ── proposal → plan → generate (the user approves each step) ───────────────
RATIOS = ("1:1", "4:5", "9:16", "16:9")
MAX_VARIANTS = 4


def _ratio(value) -> str:
    return value if value in RATIOS else "4:5"


def _variants(value) -> int:
    try:
        return max(1, min(MAX_VARIANTS, int(value or 2)))
    except (TypeError, ValueError):
        return 2


class ProposalError(ValueError):
    """The proposal is not in a state that allows this step."""


def _claim(brand_id: str, chat_id: str, msg_id: str, frm: str, to: str, **fields) -> dict:
    """Move one proposal card from status `frm` to `to` atomically (a double
    click starts nothing twice); returns the card as it was."""
    found: dict = {}

    def apply(chat):
        for m in chat["messages"]:
            if m["id"] == msg_id and m.get("kind") == "proposal":
                if m.get("status") != frm:
                    raise ProposalError(f"this proposal is {m.get('status')}, not {frm}")
                found.update(m)
                m.update(status=to, **fields)
                return
        raise ProposalError("no such proposal")

    _update(brand_id, chat_id, apply)
    return found


def approve_proposal(brand_id: str, chat_id: str, msg_id: str, starters: dict,
                     brief: str = "", ratio: str = "", variants=None, typeset: str = "") -> str:
    """The user approved (maybe with another ratio, count or brief): plan the
    concepts in the background. Returns the job id."""
    card = load_chat(brand_id, chat_id) or {}
    current = next((m for m in card.get("messages", []) if m["id"] == msg_id), {})
    brief = (brief or current.get("brief") or "").strip()
    if not brief:
        raise ProposalError("the brief is empty")
    ratio, n = _ratio(ratio or current.get("ratio")), _variants(variants or current.get("variants"))
    from .brief.typesets import valid

    typeset = valid(typeset or current.get("typeset") or "")
    _claim(brand_id, chat_id, msg_id, "pending", "planning", brief=brief, ratio=ratio, variants=n, typeset=typeset,
           planning_since=time.time(), stage="")
    references = _take_references(brand_id, chat_id)
    if references:
        _patch_message(brand_id, chat_id, msg_id, references=references)
    try:
        job_id = starters["create"](brand_id, brief, ratio, n, typeset=typeset)
    except Exception as e:  # the card must not stay "planning" forever
        log.exception("[%s] creating the job for %s failed", chat_id, msg_id)
        _patch_message(brand_id, chat_id, msg_id, status="failed", error=str(e)[:300])
        _restore_references(brand_id, chat_id, references)
        raise ProposalError(f"could not start the job: {str(e)[:200]}") from e
    _patch_message(brand_id, chat_id, msg_id, job_id=job_id)
    set_context(brand_id, chat_id, job_id=job_id, draft="")
    threading.Thread(target=_plan, args=(brand_id, chat_id, msg_id, job_id, starters, references), daemon=True).start()
    return job_id


def _plan(brand_id: str, chat_id: str, msg_id: str, job_id: str, starters: dict,
          references: list[str] | None = None) -> None:
    """Curate first (starters["curate"], when given), then plan; when a gap
    needs the user's answer the plan waits (chat_curation resumes it)."""
    curation: dict | None = {}
    prepare = starters.get("curate")
    if prepare is not None:
        try:
            curation = prepare(brand_id, chat_id, msg_id)
        except Exception:  # curation is a boost: the plan goes on without it
            log.exception("[%s] curating %s failed; planning without a shortlist", chat_id, msg_id)
            curation = {}
        if curation is None:
            return  # a question waits for the user
    run_plan(brand_id, chat_id, msg_id, job_id, starters, references, curation)


def run_plan(brand_id: str, chat_id: str, msg_id: str, job_id: str, starters: dict,
             references: list[str] | None = None, curation: dict | None = None) -> None:
    from .brief.fastplan import using_references
    from .brief.shortlist import using_curation

    from .brief import progress

    def show(stage: str) -> None:
        _patch_message(brand_id, chat_id, msg_id, stage=stage)

    try:
        with progress.reporting(show):
            if references:
                progress.report("reading your references")
            recipes = _describe_references(references or [])
            unread = len([p for p in references or [] if Path(p).exists()]) - len(recipes)
            if unread > 0:
                them = "them" if unread > 1 else "it"
                _patch_message(brand_id, chat_id, msg_id, ref_warning=(
                    f"{unread} style reference{'s' if unread > 1 else ''} could not be read "
                    f"(the vision model did not answer), so the plan was made without {them}. "
                    f"Add {them} again later to use {them}."))
            with using_references(recipes), using_curation(curation or None):
                job = starters["plan"](job_id, brand_id)
        ok = job is not None and job.status == "planned" and job.plans
        error = "" if ok else (getattr(job, "error", "") or "no usable plan")
    except Exception as e:  # the card must leave "planning" whatever happens
        log.exception("[%s] planning %s failed", chat_id, job_id)
        ok, error = False, str(e)[:300]
    if ok:
        _patch_message(brand_id, chat_id, msg_id, status="planned", stage="")
    else:
        _patch_message(brand_id, chat_id, msg_id, status="failed", error=error, stage="")
        _restore_references(brand_id, chat_id, references or [])


def generate_from_plan(brand_id: str, chat_id: str, msg_id: str, edits: list, starters: dict) -> str:
    """The user approved the plan (with their edits): paint and compose it."""
    from .brief.plan_edit import apply_edits

    card = next((m for m in (load_chat(brand_id, chat_id) or {}).get("messages", []) if m["id"] == msg_id), None)
    if not card or card.get("kind") != "proposal" or not card.get("job_id"):
        raise ProposalError("no planned proposal")
    job = store.load_job(brand_id, card["job_id"])
    if job is None or job.status != "planned" or not job.plans:
        raise ProposalError("the plan is not ready")
    ids = {a.id for a in store.load_catalog(brand_id)}
    plans = apply_edits(job.plans, edits, ids)  # raises PlanEditError before anything changes
    _claim(brand_id, chat_id, msg_id, "planned", "generating")
    job.plans, job.n_variants = plans, len(plans)
    store.save_job(brand_id, job)
    starters["run"](brand_id, job.id, job.ratio)
    threading.Thread(target=watch_job, args=(brand_id, chat_id, job.id), daemon=True).start()
    return job.id


# ── the agent ───────────────────────────────────────────────────────────────
TOOLS = [
    {"type": "function", "function": {
        "name": "propose_design", "description": "Propose new marketing visuals (flyer, ad, social post, poster, infographic) for the brand. Shows the user a card to approve (they can change the number of variants and the aspect ratio); nothing is made until they approve and then approve the plan.",
        "parameters": {"type": "object", "properties": {
            "brief": {"type": "string", "description": "What to make and what it should say: format, offer, audience, key facts or stats. Carry the user's facts (offers, prices, codes, dates, names) and explicit design directions over word for word."},
            "ratio": {"type": "string", "enum": ["1:1", "4:5", "9:16", "16:9"]},
            "variants": {"type": "integer", "minimum": 1, "maximum": 4}},
            "required": ["brief"]}}},
    {"type": "function", "function": {
        "name": "edit", "description": "Change the current design: copy, colours, sizes, positions, swap or add brand assets, or repaint the background.",
        "parameters": {"type": "object", "properties": {
            "instruction": {"type": "string", "description": "The change, in plain words."},
            "draft": {"type": "string", "description": "Optional draft id to edit; defaults to the latest one."}},
            "required": ["instruction"]}}},
    {"type": "function", "function": {
        "name": "find_assets", "description": "Search the brand's indexed assets (logos, icons, illustrations) and show them.",
        "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}}},
    {"type": "function", "function": {
        "name": "brand_info", "description": "The brand's palette, typography, art style and rules.",
        "parameters": {"type": "object", "properties": {}}}},
    *chat_tools.TOOLS,
]

SYSTEM = """You are the design assistant for the brand {brand}. You make marketing visuals by calling tools. Today is {today}.
- To make something new, call propose_design with a full brief (format, message, facts). The user approves it and then reviews the plan before anything is painted. Keep every fact the user gave (offers, prices, codes, dates, names) and every explicit direction about the design word for word; do not add facts or design choices of your own, and do not restate the brand kit (colours, fonts, logo rules): the designer already has it. Pick a ratio that fits (flyer 4:5, story 9:16, post 1:1, banner 16:9) and 2 variants unless asked.
- To change the current design, call edit with the change in plain words. Current design: {current}.
- Use find_assets to show the brand's assets (results carry ids), pin_asset when the user wants a specific asset used ("use the owl"), curate_assets when they ask what you would use, and brand_info for its rules when it helps.
- Ask a clarifying question with ask_user (short options, free text allowed) only when the answer would change the design: audience, offer, must-have assets, tone or format. At most 3 questions before a proposal; otherwise act on what you have. After ask_user, stop and wait for the answer.
- The chat as it stands now (cards change after they are posted; trust this over earlier messages):
{cards}
- After propose_design, tell the user in one short sentence to check the settings and approve. Generation takes several minutes once they do; the progress shows up in the chat on its own. Do not invent results."""


def _brand_info(brand_id: str) -> str:
    g = store.load_grammar(brand_id)
    pal = ", ".join(f"{p.get('name', '')} {p.get('hex', '')}".strip() for p in (g.palette or [])[:8])
    rules = "; ".join(f"{r.name}: {r.then}" for r in (g.context_rules or [])[:5])
    return (f"Palette: {pal or 'unknown'}. Typography: {g.typography or {}}. Art style: {g.art_style or 'not set'}. "
            f"Rules: {rules or 'none'}. Don'ts: {', '.join(g.donts[:6]) or 'none'}.")


def search_assets(brand_id: str, query: str, chat_id: str = "") -> list:
    """Word match over name, kind, tags and meaning, best first ('logos and
    icons' finds both); no match shows the placeable elements."""
    words = {w.rstrip("s") for w in query.lower().replace(",", " ").split() if len(w) > 2 and w not in ("and", "the", "show", "brand")}
    catalog = [a for a in store.library(store.load_catalog(brand_id), chat_id) if a.png and a.kind != "doc"]

    def hits(a) -> int:
        hay = " ".join([a.name, a.kind, a.semantic, a.cls, *a.tags]).lower()
        return sum(1 for w in words if w in hay)

    ranked = sorted((a for a in catalog if hits(a)), key=hits, reverse=True)
    return ranked or [a for a in catalog if a.cls == "element"]


def _dispatch(brand_id: str, chat_id: str, starters: dict, state: dict | None = None):
    state = {} if state is None else state

    def run(name: str, args: dict) -> str:
        log.info("[%s] tool %s %s", chat_id, name, json.dumps(args)[:200])
        chat = load_chat(brand_id, chat_id) or {}
        ctx = chat.get("context", {})
        if name == "propose_design":
            brief = str(args.get("brief") or "").strip()
            if not brief:
                return "error: a brief is required"
            ratio, n = _ratio(args.get("ratio")), _variants(args.get("variants"))
            brand = store.get_brand(brand_id)
            post(brand_id, chat_id, "step", brief, step="Design proposal", kind="proposal",
                 brief=brief, ratio=ratio, variants=n, typeset=brand.typeset if brand else "brand", status="pending")
            return (f"proposal shown: {n} variants at {ratio}. NOTHING is being made yet: the user must approve it "
                    "(and may change the variants or ratio), then review the plan. Ask them to check and approve.")
        if name == "edit":
            job_id = ctx.get("job_id")
            if not job_id or not ctx.get("draft"):
                return "error: there is no finished design to edit yet"
            parent = str(args.get("draft") or ctx["draft"])
            from .flow import ensure_variant_drafts

            ensure_variant_drafts(brand_id, job_id)
            try:  # the same guarded start as the edit API: busy jobs and missing drafts refuse
                edit_id = starters["edit"](brand_id, job_id, parent, str(args.get("instruction") or ""))
            except (RuntimeError, ValueError, KeyError) as e:
                log.warning("[%s] edit on %s/%s refused: %s", chat_id, job_id, parent, e)
                return f"error: the edit could not start ({e})"
            threading.Thread(target=watch_edit, args=(brand_id, chat_id, job_id, edit_id), daemon=True).start()
            return (f"started editing {parent} of {job_id}. NOT done yet: the refined design will appear in the "
                    "chat when ready. Say you are working on it; do not claim it is changed.")
        if name == "find_assets":
            hits = search_assets(brand_id, str(args.get("query") or ""), chat_id)[:8]
            if not hits:  # an empty search adds no card: the agent may search several times
                if not store.load_catalog(brand_id):
                    return ("no matching assets: this brand has no assets yet, do not search again; "
                            "the design is made from type, shapes and a painted scene")
                return "no matching assets for that query"
            imgs = [{**i, "asset_id": a.id} for a in hits for i in [_img(a.png, a.name)] if i]
            post(brand_id, chat_id, "step", f"{len(hits)} matching assets", imgs, step="Brand assets",
                 assets=[{"id": a.id, "name": a.name, "png": a.png} for a in hits])
            return ", ".join(f"{a.name} (id {a.id})" for a in hits)
        if name == "brand_info":
            return _brand_info(brand_id)
        if name in chat_tools.NAMES:
            return chat_tools.run(brand_id, chat_id, name, args, state)
        return f"error: unknown tool {name}"

    return run


def reply(brand_id: str, chat_id: str, starters: dict) -> None:
    """Run the agent on what happened since its last reply, continuing the
    chat's stored conversation (chat_context); post its answer (never raises)."""
    from . import chat_context, llm

    with chat_context.agent_turn():
        try:
            chat = load_chat(brand_id, chat_id) or {}
            brand = (store.get_brand(brand_id).name if store.get_brand(brand_id) else "") or brand_id
            ctx = chat.get("context", {})
            current = f"job {ctx['job_id']} draft {ctx['draft']}" if ctx.get("draft") else "none yet"
            sent, synced = chat_context.history(chat)
            log.info("[%s] agent replying (%d messages in the conversation)", chat_id, len(sent))
            state: dict = {}
            system = SYSTEM.format(brand=brand, current=current, today=date.today().isoformat(),
                                   cards=chat_context.state(chat))
            answer, added = llm.run_agent(system, sent, TOOLS, _dispatch(brand_id, chat_id, starters, state),
                                          max_rounds=4, should_stop=lambda: bool(state.get("stop")))
            record = chat_context.updated(sent, added, synced)
            _update(brand_id, chat_id, lambda c: c.update(agent=record))
            if state.get("stop") and not (answer or "").strip():
                return  # a question card is the reply; the answer resumes the agent
            post(brand_id, chat_id, "assistant", (answer or "Done.").strip())
        except Exception as e:  # the chat must always answer, even when the model is down
            log.warning("[%s] agent reply failed", chat_id, exc_info=True)
            post(brand_id, chat_id, "assistant", f"I couldn't reach the model just now ({str(e)[:120]}). Try again in a minute.")
