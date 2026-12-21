import logging
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Body, Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import config, edits, flow, ingest_runner, jobguard, manual_save, store
from .ingest import roles
from .ids import is_valid_id, validate_id, validate_optional_id

log = logging.getLogger("crux.api")
PATH_IDS = ("brand_id", "job_id", "chat_id", "edit_id", "msg_id", "ref_id")


def _check_path_ids(request: Request) -> None:
    """Every id in the URL path (and ?draft=) reaches the filesystem: check it."""
    for name in PATH_IDS:
        if name in request.path_params:
            validate_id(request.path_params[name], name)
    validate_optional_id(request.query_params.get("draft", ""), "draft")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    config.BRANDS_DIR.mkdir(parents=True, exist_ok=True)  # brands/ is untracked scratch storage
    stats = jobguard.startup_sweep()
    log.info("startup sweep: %s", stats)
    yield


app = FastAPI(title="Crux Agentic Image Editor", lifespan=lifespan, dependencies=[Depends(_check_path_ids)])
app.add_middleware(
    CORSMiddleware,
    allow_origins=config.CORS_ORIGINS,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.mount("/files", StaticFiles(directory=str(config.WORKSPACE)), name="files")


class BrandReq(BaseModel):
    id: str
    name: str = ""
    typeset: str = "brand"


class IngestReq(BaseModel):
    root: str = ""


class JobReq(BaseModel):
    use_case: str
    ratio: str = "1:1"
    variants: int = 4
    folder: str = ""


class EditReq(BaseModel):
    parent: str = ""
    instruction: str


class RunReq(BaseModel):
    ratio: str = ""


@app.get("/api/health")
def health():
    store.ensure_migrated()
    brands = store.list_brands()
    image_model = (
        config.FAL_IMAGE_MODEL
        if config.IMAGE_BACKEND == "fal"
        else config.CF_I2I_MODEL
        if config.IMAGE_BACKEND == "cloudflare"
        else config.image_model_label()
    )
    return {
        "ok": True,
        "brands": [b.id for b in brands],
        "text_backend": config.resolve_text_backend(),
        "image_backend": config.IMAGE_BACKEND,
        "image_model": image_model,
    }


@app.get("/api/brands")
def brands():
    out = []
    for b in store.list_brands():
        d = b.model_dump()
        d["assets"] = len(store.load_catalog(b.id))
        d["jobs"] = len(store.list_jobs(b.id))
        out.append(d)
    return out


@app.post("/api/brands")
def create_brand(req: BrandReq):
    bid = "".join(c if c.isalnum() or c in "_-" else "_" for c in req.id.lower())[:32]
    if not bid:
        raise HTTPException(400, "bad id")
    from .brief import typesets

    if req.typeset not in typesets.TYPESETS:
        raise HTTPException(400, "unknown typography preset")
    b = store.create_brand(bid, req.name or bid, typeset=req.typeset)
    return b.model_dump()


@app.get("/api/typesets")
def list_typesets():
    """The type presets a brand or a request can pick."""
    from .brief import typesets

    return typesets.options()


class BrandPatch(BaseModel):
    typeset: str


@app.patch("/api/brands/{brand_id}")
def patch_brand(brand_id: str, req: BrandPatch):
    """Change the brand's default typography preset."""
    from .brief import typesets

    b = store.get_brand(brand_id)
    if not b:
        raise HTTPException(404, "brand not found")
    if req.typeset not in typesets.TYPESETS:
        raise HTTPException(400, "unknown typography preset")
    b.typeset = req.typeset
    store.save_brand(b)
    return b.model_dump()


def _brand_or_404(brand_id: str):
    b = store.get_brand(brand_id)
    if not b:
        raise HTTPException(404, "brand not found")
    return b


@app.get("/api/brands/{brand_id}")
def get_brand(brand_id: str):
    b = store.get_brand(brand_id)
    if not b:
        raise HTTPException(404, "brand not found")
    d = b.model_dump()
    d["assets"] = len(store.load_catalog(brand_id))
    d["jobs"] = store.list_jobs(brand_id)
    d["tree"] = store.folder_tree(brand_id)
    g = store.load_grammar(brand_id)
    d["rules"] = {
        "brand": g.brand,
        "palette": g.palette,
        "context_rules": [r.model_dump() for r in g.context_rules],
        "techniques": [t.model_dump() for t in g.techniques],
        "logo_rules": g.logo_rules,
        "safe_zones": g.safe_zones,
        "donts": g.donts,
    }
    return d


@app.post("/api/brands/{brand_id}/ingest")
def ingest(brand_id: str, req: IngestReq):
    brand = store.get_brand(brand_id) or store.create_brand(brand_id)
    root = req.root or brand.source_root or str(config.ROOT / "Brand Kit")
    try:
        resolved = ingest_runner.check_root(root)
        ingest_runner.start(brand_id, str(resolved))
    except ingest_runner.BadRoot as e:
        raise HTTPException(400, str(e)) from e
    except ingest_runner.IngestBusy as e:
        raise HTTPException(409, str(e)) from e
    return {"ok": True, "status": "running", "root": str(resolved)}


@app.get("/api/brands/{brand_id}/ingest_status")
def ingest_status(brand_id: str):
    return ingest_runner.state(brand_id) or {"running": False, "log": [], "result": None}


async def _save_upload(f: UploadFile, dest: Path) -> bool:
    """Save one uploaded image (False when its type is not supported); 413 when too big."""
    name = Path(f.filename or "asset.png").name
    if Path(name).suffix.lower() not in ingest_runner.IMAGE_EXTS:
        return False
    data = await f.read(config.UPLOAD_MAX_BYTES + 1)
    if len(data) > config.UPLOAD_MAX_BYTES:
        raise HTTPException(413, f"{name} is larger than {config.UPLOAD_MAX_BYTES // (1024 * 1024)} MB")
    ingest_runner.unique_name(dest, name).write_bytes(data)
    return True


@app.post("/api/brands/{brand_id}/upload")
async def upload_assets(brand_id: str, files: list[UploadFile] = File(...)):
    """Drop files from the UI — saved under workspace/uploads and indexed in the background."""
    return await _upload_to_library(brand_id, files)


async def _upload_to_library(brand_id: str, files: list[UploadFile], forced_cls: str = "") -> dict:
    """Save the files into a fresh upload folder and index it in the background;
    forced_cls is the user's element/reference choice, locked at ingest."""
    if not store.get_brand(brand_id):
        store.create_brand(brand_id)
    if not files:
        raise HTTPException(400, "no files")
    if len(files) > config.INGEST_MAX_FILES:
        raise HTTPException(400, f"too many files (max {config.INGEST_MAX_FILES})")
    dest = config.WORKSPACE / "uploads" / brand_id / str(int(time.time() * 1000))
    dest.mkdir(parents=True, exist_ok=True)
    n = 0
    for f in files:
        n += await _save_upload(f, dest)
    if not n:
        raise HTTPException(400, "no supported image files (png/jpg/webp/svg)")
    if forced_cls:
        roles.write_forced(dest, forced_cls)
    ingest_runner.start_when_free(brand_id, str(dest))  # queued behind a running ingest
    return {"ok": True, "root": str(dest), "files": n, "status": "running"}


@app.get("/api/brands/{brand_id}/tree")
def tree(brand_id: str):
    _brand_or_404(brand_id)
    return store.folder_tree(brand_id)


@app.get("/api/brands/{brand_id}/assets")
def assets(
    brand_id: str,
    folder: str = "",
    q: str = "",
    kind: str = "",
    color: str = "",
    use_case: str = "",
    mismatch: int = 0,
):
    _brand_or_404(brand_id)
    out = store.query_assets(brand_id, folder=folder, q=q, kind=kind, color=color, use_case=use_case, mismatch=bool(mismatch))
    return [a.model_dump() for a in out]


@app.get("/api/brands/{brand_id}/rules")
def rules(brand_id: str):
    _brand_or_404(brand_id)
    g = store.load_grammar(brand_id)
    return g.model_dump()


@app.get("/api/brands/{brand_id}/jobs")
def jobs(brand_id: str):
    _brand_or_404(brand_id)
    return store.list_jobs(brand_id)


def _run_safe(job_id: str, brand_id: str, ratio: str):
    try:
        flow.run_job(job_id, brand_id, ratio or None)
    except Exception as e:
        log.exception("[%s] run failed", job_id)

        def fail(job):
            job.status = "failed"
            job.error = str(e)
            job.log.append(f"error: {e}")

        store.mutate_job(brand_id, job_id, fail)


@app.post("/api/brands/{brand_id}/jobs")
def create_job(brand_id: str, req: JobReq):
    if not store.get_brand(brand_id):
        raise HTTPException(404, "brand not found")
    job = flow.create_job(brand_id, req.use_case, req.ratio, req.variants, req.folder)
    threading.Thread(target=_run_safe, args=(job.id, brand_id, req.ratio), daemon=True).start()
    return job.model_dump(by_alias=True)


@app.post("/api/brands/{brand_id}/jobs/{job_id}/run")
def run_job(brand_id: str, job_id: str, req: RunReq | None = None):
    """(Re)run a job. A run rebuilds the job from scratch (drafts included), so
    it only starts on a job that is not already running or editing."""
    try:
        jobguard.claim_status(brand_id, job_id, jobguard.RUNNABLE, "briefing")
    except KeyError as e:
        raise HTTPException(404, "not found") from e
    except jobguard.JobBusy as e:
        raise HTTPException(409, str(e)) from e
    threading.Thread(target=_run_safe, args=(job_id, brand_id, req.ratio if req else ""), daemon=True).start()
    return {"ok": True, "id": job_id}


@app.get("/api/brands/{brand_id}/jobs/{job_id}")
def get_job(brand_id: str, job_id: str):
    jobguard.ensure_generated(brand_id, job_id)  # old jobs: saves only when it adds the root draft
    job = store.load_job(brand_id, job_id)
    if not job:
        raise HTTPException(404, "not found")
    return job.model_dump(by_alias=True)


@app.get("/api/brands/{brand_id}/jobs/{job_id}/manifest")
def get_manifest(brand_id: str, job_id: str, draft: str = "generated"):
    p = jobguard.manifest_file(brand_id, job_id, draft)
    if not p.exists():
        raise HTTPException(404, "manifest not ready")
    return FileResponse(p)


@app.put("/api/brands/{brand_id}/jobs/{job_id}/manifest")
def put_manifest(brand_id: str, job_id: str, draft: str = "generated", body: dict = Body(...)):
    """Save the canvas: the body (a whole manifest, as GET returns it) becomes a
    new child draft of `draft`, re-rendered so its preview matches the canvas."""
    jobguard.ensure_generated(brand_id, job_id)
    try:
        new_id = manual_save.save_manual_draft(brand_id, job_id, draft or "generated", body)
    except KeyError as e:
        raise HTTPException(404, "not found") from e
    except jobguard.DraftMissing as e:
        raise HTTPException(404, str(e)) from e
    except jobguard.JobBusy as e:
        raise HTTPException(409, str(e)) from e
    except manual_save.BadManifest as e:
        raise HTTPException(400, str(e)) from e
    return {"draft": new_id}


@app.get("/api/brands/{brand_id}/jobs/{job_id}/edits/{edit_id}")
def get_edit(brand_id: str, job_id: str, edit_id: str):
    job = store.load_job(brand_id, job_id)
    if not job:
        raise HTTPException(404, "not found")
    for e in job.edits:
        if e.id == edit_id:
            return e.model_dump()
    raise HTTPException(404, "edit not found")


def _edit_safe(brand_id: str, job_id: str, parent: str, instruction: str, runner=None,
               prev_status: str = "done", chat_id: str = "", edit_id: str = ""):
    """Run one edit; on failure the draft fails, the job gets back the status it
    had before the edit claimed it, and the chat (if any) hears about it."""
    try:
        if runner is not None:
            runner(brand_id, job_id, parent)
        else:
            create_edit_draft(brand_id, job_id, parent, instruction, edit_id, prev_status)
    except Exception as e:
        logging.getLogger("crux.edit").exception("[%s] edit on %s failed", job_id, parent)
        marked = jobguard.fail_edit(brand_id, job_id, prev_status, str(e), edit_id)
        if chat_id and not marked:  # no failed draft for the chat watcher to report
            chat_mod.post(brand_id, chat_id, "assistant", f"The edit failed: {str(e)[:200]}", job_id=job_id)


def _claim_edit_or_http(brand_id: str, job_id: str, parent: str, instruction: str) -> tuple[str, str]:
    try:
        return jobguard.claim_edit(brand_id, job_id, parent, instruction)
    except KeyError as e:
        raise HTTPException(404, "not found") from e
    except jobguard.JobBusy as e:
        raise HTTPException(409, str(e)) from e
    except jobguard.DraftMissing as e:
        raise HTTPException(404, str(e)) from e


@app.post("/api/brands/{brand_id}/jobs/{job_id}/edits")
def post_edit(brand_id: str, job_id: str, req: EditReq):
    parent = validate_optional_id(req.parent, "parent") or "generated"
    jobguard.ensure_generated(brand_id, job_id)
    edit_id, prev = _claim_edit_or_http(brand_id, job_id, parent, req.instruction)
    threading.Thread(target=_edit_safe, args=(brand_id, job_id, parent, req.instruction, None, prev, "", edit_id),
                     daemon=True).start()
    return {"ok": True, "edit_id": edit_id}


class AutofixReq(BaseModel):
    parent: str = ""
    chat_id: str = ""


@app.post("/api/brands/{brand_id}/jobs/{job_id}/autofix")
def post_autofix(brand_id: str, job_id: str, req: AutofixReq):
    """One judge-and-refine pass on a draft's placement; the result is a new draft.
    With chat_id, the chat shows it starting and posts the result when ready."""
    from .autofix import LABEL, create_autofix_draft

    parent = validate_optional_id(req.parent, "parent") or "generated"
    validate_optional_id(req.chat_id, "chat_id")
    job = store.load_job(brand_id, job_id)
    if not job:
        raise HTTPException(404, "not found")
    if req.chat_id:
        _chat_or_404(brand_id, req.chat_id)
    known = {e.id for e in job.edits}
    try:  # the job is marked editing atomically; the runner adds its own draft
        prev = jobguard.claim_status(brand_id, job_id, jobguard.EDITABLE, "editing")
    except jobguard.JobBusy as e:
        raise HTTPException(409, "the job is busy; try again when it is done") from e
    except KeyError as e:
        raise HTTPException(404, "not found") from e
    if req.chat_id:
        chat_mod.post(brand_id, req.chat_id, "user", f"{LABEL} on {parent}")
        threading.Thread(target=chat_mod.watch_edit, args=(brand_id, req.chat_id, job_id, "", known),
                         daemon=True).start()
    threading.Thread(
        target=_edit_safe, args=(brand_id, job_id, parent, "", create_autofix_draft, prev, req.chat_id), daemon=True
    ).start()
    return {"ok": True}


def create_edit_draft(brand_id: str, job_id: str, parent: str, instruction: str,
                      edit_id: str = "", prev_status: str = "done"):
    """Make the claimed draft `edit_id` (claimed here when called directly).
    Only the draft's own fields and the job status are written back, merged
    into the job as it is at the end — never a stale snapshot of the whole job."""
    parent = parent or "generated"
    if not edit_id:
        jobguard.ensure_generated(brand_id, job_id)
        edit_id, prev_status = jobguard.claim_edit(brand_id, job_id, parent, instruction)
    edir = store.job_dir(brand_id, job_id) / "edits" / edit_id
    edir.mkdir(parents=True, exist_ok=True)

    flow.ensure_finalized(brand_id, job_id)  # real layers ready before editing
    job = store.load_job(brand_id, job_id)
    parent_draft = next((e for e in job.edits if e.id == parent), None) if job else None
    if not parent_draft:
        raise ValueError("draft state lost during finalize")
    out = _make_edit(brand_id, parent_draft, instruction, edir)
    return jobguard.finish_edit(brand_id, job_id, edit_id, prev_status, status="done", **out)


def _make_edit(brand_id: str, parent_draft, instruction: str, edir: Path) -> dict:
    """The LLM/image work of one edit; returns the draft fields it produced."""
    manifest = edits.load_manifest(parent_draft.manifest)
    plan = edits.classify_edit(instruction, manifest, brand_id=brand_id)
    ops = plan.get("ops") or []
    out = {"ops": ops, "kind": edits.kind_of(ops), "notes": [], "fill_prompt": "", "ref_image": ""}

    new_manifest = dict(manifest)
    new_manifest["layers"] = [dict(l) for l in manifest.get("layers", [])]

    image = parent_draft.image
    # 1) layer ops — edit / remove / reposition / change_text / add_text /
    #    change_asset / change_color / add_asset — mutate the manifest deterministically
    new_manifest, notes, bg_op = edits.apply_ops(new_manifest, ops, brand_id)
    out["notes"].extend(notes)
    # 2) re-fit copy after content/box changes, then persist the layer state
    new_manifest = edits.refit_text(new_manifest)
    # 3) readability judgement of the updated wireframe (label vs container)
    new_manifest, cnotes = edits.judge_wireframe_layers(new_manifest)
    out["notes"].extend(cnotes)
    if cnotes:
        new_manifest = edits.refit_text(new_manifest)
    # 4) background LAST — the wireframe reference shows the UPDATED layers
    if bg_op is not None:
        bg, f_prompt, wire = edits.repaint_background(
            new_manifest, bg_op.get("prompt") or instruction, edir / "bg.png", brand_id=brand_id, workdir=edir
        )
        out["fill_prompt"], out["ref_image"] = f_prompt, wire
        out["notes"].append(f"background: {(bg_op.get('prompt') or '')[:80]}")
        image = bg
    if ops:
        new_manifest, image = _readability_pass(brand_id, new_manifest, image, instruction, bg_op, edir, out)

    mpath = edir / "manifest.json"
    edits.save_manifest(mpath, new_manifest)
    out["image"], out["manifest"] = image, str(mpath)
    return out


def _readability_pass(brand_id, new_manifest, image, instruction, bg_op, edir: Path, out: dict):
    """Fresh preview, then the vision readability judgement on the composite —
    text/container recolours apply here; "background" flags repaint with forced
    fields when a new background was requested, else flip the piece's ink."""
    image = edits.preview_of(new_manifest, edits.design_path_of(new_manifest) or image, edir / "preview.png") or image
    flags = edits.judge_readability(image, new_manifest)
    if not flags:
        return new_manifest, image
    new_manifest, jnotes, overrides = edits.apply_readability(new_manifest, flags)
    out["notes"].extend(jnotes)
    if overrides and bg_op is not None:
        bg2, fp2, wire2 = edits.repaint_background(
            new_manifest,
            bg_op.get("prompt") or instruction,
            edir / "bg.png",
            brand_id=brand_id,
            workdir=edir,
            field_overrides=overrides,
        )
        out["fill_prompt"] = (out["fill_prompt"] + "\n\n[readability repaint]\n" + fp2) if out["fill_prompt"] else fp2
        out["ref_image"] = wire2
        image = bg2
    elif overrides:
        for role, fcol in overrides.items():
            ink = edits._readable_ink(fcol)
            new_manifest = edits.apply_ops(new_manifest, [{"op": "change_color", "role": role, "color": ink}], brand_id)[0]
            out["notes"].append(f"background flag on {role} → text set {ink} (no repaint)")
    new_manifest = edits.refit_text(new_manifest)
    image = edits.preview_of(new_manifest, edits.design_path_of(new_manifest) or image, edir / "preview.png") or image
    return new_manifest, image


@app.get("/api/brands/{brand_id}/refs/{asset_id}")
def get_asset_file(brand_id: str, asset_id: str):
    asset = store.get_asset(brand_id, asset_id)
    png = store.resolve_workspace_path(asset.png) if asset else ""
    if not png or not Path(png).exists():
        raise HTTPException(404, "asset not found")
    return FileResponse(png)



# ── brand chat: ingest, generate and edit from one conversation ─────────────
from . import chat as chat_mod  # noqa: E402


class ChatMsgReq(BaseModel):
    text: str


def _create_job(brand_id: str, brief: str, ratio: str, n: int, typeset: str = "") -> str:
    return flow.create_job(brand_id, brief, ratio, n, "", typeset=typeset).id


def _start_run(brand_id: str, job_id: str, ratio: str) -> None:
    threading.Thread(target=_run_safe, args=(job_id, brand_id, ratio), daemon=True).start()


def _start_edit(brand_id: str, job_id: str, parent: str, instruction: str) -> str:
    """The chat's edit tool: the same guarded claim as the edit API. Returns the
    new draft id; raises JobBusy / DraftMissing / KeyError when it cannot start."""
    parent = parent or "generated"
    if not is_valid_id(parent):
        raise jobguard.DraftMissing(f"invalid draft id '{parent[:40]}'")
    jobguard.ensure_generated(brand_id, job_id)
    edit_id, prev = jobguard.claim_edit(brand_id, job_id, parent, instruction)
    threading.Thread(target=_edit_safe, args=(brand_id, job_id, parent, instruction, None, prev, "", edit_id),
                     daemon=True).start()
    return edit_id



from . import chat_curation, routes_library  # noqa: E402

CHAT_STARTERS = {"create": _create_job, "plan": flow.plan_job, "run": _start_run, "edit": _start_edit,
                 "curate": chat_curation.curate_for_proposal}
app.include_router(routes_library.router)


def _chat_or_404(brand_id: str, chat_id: str) -> dict:
    c = chat_mod.load_chat(brand_id, chat_id)
    if c is None:
        raise HTTPException(404, "chat not found")
    return c


@app.get("/api/brands/{brand_id}/chats")
def list_chats(brand_id: str):
    _brand_or_404(brand_id)
    return chat_mod.list_chats(brand_id)


@app.post("/api/brands/{brand_id}/chats")
def new_chat(brand_id: str):
    if not store.get_brand(brand_id):
        raise HTTPException(404, "brand not found")
    return chat_mod.create_chat(brand_id)


@app.get("/api/brands/{brand_id}/chats/{chat_id}")
def get_chat(brand_id: str, chat_id: str, after: int = 0):
    c = _chat_or_404(brand_id, chat_id)
    return {**c, "messages": c["messages"][max(0, after):], "total": len(c["messages"])}


@app.post("/api/brands/{brand_id}/chats/{chat_id}/messages")
def chat_message(brand_id: str, chat_id: str, req: ChatMsgReq):
    _chat_or_404(brand_id, chat_id)
    text = req.text.strip()[:4000]
    if not text:
        raise HTTPException(400, "empty message")
    chat_mod.post(brand_id, chat_id, "user", text)
    threading.Thread(target=chat_mod.reply, args=(brand_id, chat_id, CHAT_STARTERS), daemon=True).start()
    return {"ok": True}


class FocusReq(BaseModel):
    job_id: str
    draft: str


@app.post("/api/brands/{brand_id}/chats/{chat_id}/focus")
def chat_focus(brand_id: str, chat_id: str, req: FocusReq):
    """Choose the variant / draft the next edit applies to."""
    _chat_or_404(brand_id, chat_id)
    validate_id(req.job_id, "job_id")
    validate_id(req.draft, "draft")
    if not store.load_job(brand_id, req.job_id):
        raise HTTPException(404, "job not found")
    chat_mod.focus(brand_id, chat_id, req.job_id, req.draft)
    return {"ok": True}


async def _read_reference(f: UploadFile) -> tuple[str, str, bytes]:
    """(display name, extension, bytes) of one style reference: a real raster
    image under the upload cap, or 400/413."""
    import io

    from PIL import Image, UnidentifiedImageError

    name = Path(f.filename or "reference.png").name[:80]
    ext = Path(name).suffix.lower()
    if ext not in chat_mod.REF_EXTS:
        raise HTTPException(400, f"{name}: a style reference must be a PNG, JPEG or WebP image")
    data = await f.read(config.UPLOAD_MAX_BYTES + 1)
    if len(data) > config.UPLOAD_MAX_BYTES:
        raise HTTPException(413, f"{name} is larger than {config.UPLOAD_MAX_BYTES // (1024 * 1024)} MB")
    try:
        with Image.open(io.BytesIO(data)) as im:
            im.verify()
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError) as e:
        raise HTTPException(400, f"{name} is not a readable image") from e
    return name, ext, data


async def _save_references(brand_id: str, chat_id: str, files: list[UploadFile]) -> dict:
    """Style references for the next design: kept with the chat under a fresh
    id (never the uploaded name), not added to the brand catalog."""
    import uuid

    if len(files) > chat_mod.MAX_REFS:
        raise HTTPException(400, f"too many references (max {chat_mod.MAX_REFS})")
    read = [await _read_reference(f) for f in files]  # all checked before anything is written
    folder = chat_mod.refs_dir(brand_id, chat_id)
    folder.mkdir(parents=True, exist_ok=True)
    saved = []
    for name, ext, data in read:
        ref_id = uuid.uuid4().hex[:12]
        path = folder / f"{ref_id}{ext}"
        path.write_bytes(data)
        saved.append({"id": ref_id, "path": str(path), "name": name})
    pending = chat_mod.add_references(brand_id, chat_id, saved)
    return {"ok": True, "files": len(saved), "references": pending}


USE_AS = ("asset", "reference")


@app.post("/api/brands/{brand_id}/chats/{chat_id}/upload")
async def chat_upload(brand_id: str, chat_id: str, files: list[UploadFile] = File(...),
                      as_reference: bool = Form(False), use_as: str = Form("asset"), save: bool = Form(True)):
    """Files dropped into the chat, used as an asset or as a style reference
    (use_as). save=true: into the brand library, indexed with the user's choice
    locked; save=false: for this chat only (a pending style reference, or a
    pinned asset). as_reference=true is the old form of use_as=reference, save=false."""
    _chat_or_404(brand_id, chat_id)
    if not files:
        raise HTTPException(400, "no files")
    if as_reference:
        use_as, save = "reference", False
    if use_as not in USE_AS:
        raise HTTPException(400, f"use_as must be one of {', '.join(USE_AS)}")
    if use_as == "reference" and not save:
        res = await _save_references(brand_id, chat_id, files)
    elif not save:
        res = await _save_chat_assets(brand_id, chat_id, files)
    else:
        res = await _save_chat_library_upload(brand_id, chat_id, files, use_as)
        return res  # planning waiting on an upload resumes once it is indexed
    routes_library.resume_after_upload(brand_id, chat_id)
    return res


async def _save_chat_assets(brand_id: str, chat_id: str, files: list[UploadFile]) -> dict:
    """Assets for this chat's designs only: checked, kept with the chat, pinned."""
    from . import chat_pins

    if len(files) > chat_mod.MAX_REFS:
        raise HTTPException(400, f"too many files (max {chat_mod.MAX_REFS})")
    read = [await _read_reference(f) for f in files]  # all checked before anything is written
    pins = chat_pins.save_chat_upload(brand_id, chat_id, read)
    return {"ok": True, "files": len(pins), "pins": chat_pins.pins_of(chat_mod.load_chat(brand_id, chat_id) or {})}


async def _save_chat_library_upload(brand_id: str, chat_id: str, files: list[UploadFile], use_as: str) -> dict:
    """Into the brand library with the user's choice locked; once indexed, the
    files are pinned for this chat and a plan waiting for them resumes."""
    from . import chat_pins

    if use_as == "reference":  # a reference is read as a picture: raster images only
        for f in files:
            if Path(f.filename or "").suffix.lower() not in chat_mod.REF_EXTS:
                raise HTTPException(400, f"{Path(f.filename or '').name[:80]}: a reference must be a PNG, JPEG or WebP image")
    names = [Path(f.filename or "").name for f in files]
    res = await _upload_to_library(brand_id, files, "reference" if use_as == "reference" else "element")
    chat_mod.post(brand_id, chat_id, "user",
                  f"Uploaded {res['files']} file(s) as {'references' if use_as == 'reference' else 'assets'}: "
                  f"{', '.join(names)[:300]}")
    state_of = lambda: ingest_runner.state(brand_id)  # noqa: E731
    threading.Thread(target=chat_mod.watch_ingest, args=(brand_id, chat_id, state_of), daemon=True).start()
    chat_pins.pin_after_ingest(brand_id, chat_id, Path(res["root"]), state_of,
                               on_done=lambda: routes_library.resume_after_upload(brand_id, chat_id))
    return res


@app.delete("/api/brands/{brand_id}/chats/{chat_id}/refs/{ref_id}")
def chat_remove_reference(brand_id: str, chat_id: str, ref_id: str):
    """Take a pending style reference back before it is used."""
    _chat_or_404(brand_id, chat_id)
    if not chat_mod.remove_reference(brand_id, chat_id, ref_id):
        raise HTTPException(404, "reference not found")
    return {"ok": True}


class ApproveReq(BaseModel):
    brief: str = Field("", max_length=4000)
    ratio: str = ""
    typeset: str = ""
    variants: int = Field(0, ge=0, le=chat_mod.MAX_VARIANTS)


@app.post("/api/brands/{brand_id}/chats/{chat_id}/proposals/{msg_id}/approve")
def approve_proposal(brand_id: str, chat_id: str, msg_id: str, req: ApproveReq):
    """Proposal approved (with the user's ratio / variant count): plan only."""
    _chat_or_404(brand_id, chat_id)
    if req.ratio and req.ratio not in chat_mod.RATIOS:
        raise HTTPException(400, f"ratio must be one of {', '.join(chat_mod.RATIOS)}")
    from .brief import typesets

    if req.typeset and req.typeset not in typesets.TYPESETS:
        raise HTTPException(400, "unknown typography preset")
    try:
        job_id = chat_mod.approve_proposal(brand_id, chat_id, msg_id, CHAT_STARTERS,
                                           brief=req.brief, ratio=req.ratio, variants=req.variants or None,
                                           typeset=req.typeset)
    except chat_mod.ProposalError as e:
        raise HTTPException(409, str(e)) from e
    return {"ok": True, "job_id": job_id}


class PlanEditsReq(BaseModel):
    edits: list[dict] = Field(default_factory=list, max_length=chat_mod.MAX_VARIANTS)


@app.post("/api/brands/{brand_id}/chats/{chat_id}/proposals/{msg_id}/generate")
def generate_from_plan(brand_id: str, chat_id: str, msg_id: str, req: PlanEditsReq):
    """Plan approved (with the user's edits): paint and compose it."""
    from .brief.plan_edit import PlanEditError

    _chat_or_404(brand_id, chat_id)
    try:
        job_id = chat_mod.generate_from_plan(brand_id, chat_id, msg_id, req.edits, CHAT_STARTERS)
    except PlanEditError as e:
        raise HTTPException(400, str(e)) from e
    except chat_mod.ProposalError as e:
        raise HTTPException(409, str(e)) from e
    return {"ok": True, "job_id": job_id}
