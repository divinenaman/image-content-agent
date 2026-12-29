from pathlib import Path
import hashlib
import json
import logging
import os
import tempfile
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from types import SimpleNamespace

from PIL import Image, ImageDraw

from . import config, llm, store
from .brief.contact import build_contact_sheet
from .brief.craft import craft_scene
from .brief.fastplan import plan_cohorts_llm
from .compose.fill import fill_background
from .fidelity.manifest import build_manifest
from .layout import grounding, onbg
from .layout.blueprint import critique_blueprint, render_blueprint
from .layout.canvas import _brief_size, _field_fill, _rect_px, render_composite, render_layout
from .layout.rubric_fix import rubric_review
from .ingest.pipeline import run_ingest
from .models import Brief, Cohort, EditDraft, Job, TrailItem, Variant

_lock = threading.Lock()
_fin_locks: dict[str, threading.Lock] = {}


def _flock(key: str) -> threading.Lock:
    with _lock:
        return _fin_locks.setdefault(key, threading.Lock())


log = logging.getLogger("ica.job")


def _log(job: Job, msg: str):
    log.info("[%s] %s", job.id, msg)
    with _lock:
        job.log.append(msg)


def _trail(job: Job, stage: str, label: str, variant_id: str = "", image: str = "", score=None, notes=None):
    def rel(p):
        s = str(p)
        i = s.find("workspace/")
        return s[i:] if i >= 0 else s

    with _lock:
        job.trail.append(
            TrailItem(
                id=f"{len(job.trail)+1}",
                stage=stage,
                label=label,
                variant_id=variant_id,
                image=rel(image) if image else "",
                score=score,
                notes=notes or [],
                ts=time.time(),
            )
        )
        store.save_job(job.brand_id, job)


def ingest(brand_id: str, root: str, on_log=None) -> dict:
    return run_ingest(brand_id, root, on_log=on_log)


def _cohort_to_brief(job: Job, c: Cohort) -> Brief:
    brief = Brief(
        job_id=job.id,
        use_case=job.use_case,
        ratio=job.ratio,
        archetype=c.name,
        recipe_id=c.recipe_id,
        story=c.story,
        idea=c.idea,
        color_story=c.color_story,
        copy=c.copy,
        boldness=c.boldness,
        slots=c.slots,
        zones=c.zones,
        placements=c.placements,
        bg_fields=c.bg_fields,
        bg_story=c.bg_story,
        palette_refs=c.palette_refs,
        insight=c.insight,
        trend=c.trend,
        copy_zone=c.copy_zone,
        copy_ground=c.copy_ground,
        trajectory=c.trajectory,
        image_plan=c.image_plan,
        bg_prompt=c.bg_prompt,
        palette=c.palette,
        focal=c.focal,
        subject_refs=c.subject_refs,
        design_language=c.design_language,
        composition=c.composition,
        palette_roles=c.palette_roles,
    )
    return brief


def create_job(brand_id: str, use_case: str, ratio: str = "1:1", n_variants: int = 4, folder: str = "",
               typeset: str = "") -> Job:
    import uuid

    job = Job(
        id=f"job_{uuid.uuid4().hex[:10]}",
        brand_id=brand_id,
        folder=folder,
        use_case=use_case,
        ratio=ratio,
        n_variants=max(1, min(6, n_variants)),
        typeset=typeset,
    )
    store.save_job(brand_id, job)
    return job


def _design_concepts(job: Job, grammar, n_var: int) -> list[Cohort]:
    """The creative director: one LLM call per variant, the request verbatim,
    full freedom inside the brand and what the user asked for."""
    cohorts: list[Cohort] = []
    for attempt in range(2):
        try:
            cohorts = plan_cohorts_llm(job.brand_id, job.use_case, grammar, n=n_var, folder=job.folder,
                                       trajectories=config.image_profile()["trajectories"], ratio=job.ratio,
                                       typeset=job.typeset or _brand_typeset(job.brand_id))
        except Exception as e:
            _log(job, f"design planning failed ({str(e)[:80]})")
        if cohorts:
            break
        _log(job, "no usable concept — asking the creative director again")
    cohorts = [c for c in cohorts if c.placements]
    if not cohorts:
        raise RuntimeError("the planner returned no usable concept (the design model did not answer with a usable "
                           "design; see the job log)")
    return cohorts


def _brand_typeset(brand_id: str) -> str:
    brand = store.get_brand(brand_id)
    return brand.typeset if brand else "brand"


def _settle_layout(brief: Brief, brand_id: str, known_fails: set[str] | None = None) -> list[str]:
    """The design system (grid, margins, type sizes, pill hug, logo spot), the
    hard failures fixed, then the system again: the layout that gets painted.
    Failures in `known_fails` (left over when this plan was settled before) do
    not go back to the LLM: it already could not fix them.
    Mutates brief; returns notes for the job log."""
    from .layout import system
    from .layout.judge import fix_collisions, hard_failures

    brief.placements = system.apply(brief, brand_id=brand_id).placements
    if known_fails is not None and set(hard_failures(brief)) <= known_fails:
        return []
    fixed, notes = fix_collisions(brief, store.load_catalog(brand_id))
    if fixed is not brief:
        brief.placements, brief.bg_fields = fixed.placements, fixed.bg_fields
        brief.placements = system.apply(brief, brand_id=brand_id).placements
    return notes


SETTLED_FILE = "settled_plans.json"  # per plan: the settled layout's signature and its leftover failures


def _plan_signature(c: Cohort) -> str:
    body = json.dumps([[p.model_dump() for p in c.placements], [f.model_dump() for f in c.bg_fields or []]],
                      sort_keys=True, default=str)
    return hashlib.sha256(body.encode()).hexdigest()


def _read_settled(jdir: Path) -> dict:
    path = Path(jdir) / SETTLED_FILE
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError) as e:  # a corrupt note only costs one extra fix call
        log.warning("settled plans note unreadable (%s)", e)
        return {}
    return data if isinstance(data, dict) else {}


def _remember_settled(jdir: Path, c: Cohort, fails: list[str]) -> None:
    with _lock:
        data = _read_settled(jdir)
        data[c.id] = {"sig": _plan_signature(c), "fails": list(fails)}
        _write_atomic(Path(jdir) / SETTLED_FILE, json.dumps(data))


def _settled_fails(jdir: Path, c: Cohort) -> set[str] | None:
    """The failures this plan was left with when it was settled, or None when
    it was never settled or has been edited since."""
    rec = _read_settled(jdir).get(c.id)
    if not isinstance(rec, dict) or rec.get("sig") != _plan_signature(c):
        return None
    return set(rec.get("fails") or [])


def _write_atomic(path: Path, text: str) -> None:
    """Write to a temp file beside `path`, then swap it in: a reader never
    sees half a file."""
    path = Path(path)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _settle_one(job: Job, c: Cohort) -> tuple[list[str], Brief | None]:
    """(notes, settled brief or None when the raw plan stays)."""
    brief = _cohort_to_brief(job, c.model_copy(deep=True))
    try:
        return _settle_layout(brief, job.brand_id), brief
    except Exception as e:  # the raw plan is still a usable plan
        return [f"layout system skipped ({str(e)[:60]})"], None


def settle_plans(job: Job) -> None:
    """Run the layout system on each layout-first plan (in parallel), so the
    plan the user reviews is the layout that will be painted (not the planner's
    raw boxes). Background-first plans are placed on their painting, so they
    stay as planned."""
    from .layout.judge import hard_failures

    todo = [c for c in job.plans if c.trajectory != "bg"]
    if not todo:
        return
    with ThreadPoolExecutor(max_workers=len(todo)) as pool:
        results = list(pool.map(lambda c: _settle_one(job, c), todo))
    jdir = store.job_dir(job.brand_id, job.id)
    for c, (notes, brief) in zip(todo, results):  # in plan order
        for n in notes:
            _log(job, f"{c.name}: {n}")
        if brief is None:
            continue
        c.placements, c.bg_fields = brief.placements, brief.bg_fields
        try:
            _remember_settled(jdir, c, hard_failures(brief))
        except (OSError, ValueError) as e:  # without the note the plan is only checked again
            _log(job, f"{c.name}: settled note skipped ({str(e)[:60]})")


def plan_job(job_id: str, brand_id: str) -> Job:
    """Plan only: the concepts are saved on the job for the user to review and
    edit; nothing is painted until run_job is called."""
    job = store.load_job(brand_id, job_id)
    if not job:
        raise ValueError(f"unknown job {job_id}")
    job.status, job.error, job.plans = "planning", "", []
    store.save_job(brand_id, job)
    try:
        t0 = time.time()
        job.plans = _design_concepts(job, store.load_grammar(brand_id), max(1, min(6, job.n_variants or 2)))
        settle_plans(job)
        job.status = "planned"
        _log(job, f"planned {len(job.plans)} concepts in {time.time() - t0:.1f}s — waiting for approval")
    except Exception as e:
        job.status, job.error = "failed", str(e)[:300]
        _log(job, f"planning failed: {job.error}")
    store.save_job(brand_id, job)
    return job


def run_job(job_id: str, brand_id: str | None = None, ratio: str | None = None) -> Job:
    """Per variant (in parallel):

        plan (creative director LLM: request verbatim + brand kit + real assets)
          → layout-first: typeset → wireframe → painter paints the scene from it
          → background-first: painter paints the scene → vision places the pieces
        → logo colourway → review (placement + readability, MAX_JUDGE_ROUNDS)
        → composite (painting at the bottom, real pieces on top, in code)
        → winner manifest (bg raster + live layers)
    """
    bid = brand_id
    if not bid:
        found = store.find_job(job_id)
        if not found:
            raise ValueError(f"unknown job {job_id}")
        bid, _ = found
    job = store.load_job(bid, job_id)
    if not job:
        raise ValueError(f"unknown job {job_id}")
    if ratio:
        job.ratio = ratio
    grammar = store.load_grammar(bid)
    jdir = store.job_dir(bid, job.id)

    job.status = "briefing"
    job.trail = []
    job.variants = []
    job.edits = []
    job.selected = ""
    job.error = ""
    job.log = []
    job.refining = False
    store.save_job(bid, job)
    n_var = max(1, min(6, job.n_variants or 4))

    t0 = time.time()
    if job.plans:  # approved in the chat (and maybe edited): paint exactly these
        cohorts = [c.model_copy(deep=True) for c in job.plans]
        _log(job, f"building {len(cohorts)} approved concepts")
    else:
        _log(job, f"designing {n_var} concepts, folder='{job.folder or 'all'}'")
        _trail(job, "brief", f"designing {n_var} distinct concepts")
        cohorts = _design_concepts(job, grammar, n_var)
    _log(job, f"planned {len(cohorts)} layout cohorts in {time.time() - t0:.2f}s")
    _trail(
        job,
        "brief",
        "layout specs + colour-control fields locked",
        notes=[f"{c.name} [{c.angle}]: {len(c.placements)} pieces · {c.color_story[:40]}" for c in cohorts],
    )

    def _stage(vid: str, text: str) -> None:
        """What this variant is doing right now (the chat card shows it)."""
        log.info("[%s] %s", vid, text)
        try:
            (jdir / f"{vid}_stage.txt").write_text(text)
        except OSError as e:
            _log(job, f"{vid}: stage note skipped ({e})")

    ctx = SimpleNamespace(job=job, bid=bid, jdir=jdir, grammar=grammar, stage=_stage, paint_gaps={})
    review_flags: dict[str, dict] = {}  # per variant: the review's painting flags, for the pick

    def run_variant(i: int, cohort: Cohort) -> Variant:
        vid = f"{job.id}_v{i+1}"
        _stage(vid, "choosing brand assets")
        try:  # the plan, for the chat card (shown before anything is drawn)
            import json as _json

            (jdir / f"{vid}_plan.json").write_text(_json.dumps({
                "image_plan": cohort.image_plan, "insight": cohort.insight, "trend": cohort.trend,
                "palette": cohort.palette, "headline": cohort.copy.headline}))
        except OSError as e:
            _log(job, f"{vid}: plan note skipped ({e})")
        variant = Variant(id=vid, prompt=f"{cohort.angle} | {cohort.name}", trajectory=cohort.trajectory)
        brief = _cohort_to_brief(job, cohort)
        variant.brief = brief

        _log(job, f"{vid}: idea '{cohort.name}' — {cohort.story[:60]}")

        contact = jdir / f"{vid}_contact.png"
        try:
            build_contact_sheet(bid, brief, contact)
            _trail(
                job,
                "contact",
                f"{vid.split('_')[-1]}: {len({s.asset_id for s in brief.slots})} element refs · {brief.color_story[:40]}",
                vid,
                str(contact),
                notes=[f"{s.role}→{s.asset_id}: {s.why[:48]}" for s in brief.slots],
            )
        except Exception as e:
            _log(job, f"{vid}: contact sheet skipped ({str(e)[:60]})")

        with _lock:
            job.status = "composing"

        # ── BACKGROUND-FIRST: paint the strategy-led scene (no reference, so it is
        #    clean by construction), then set the layout on its calm areas ──
        bg = jdir / f"{vid}_bg.png"
        painted = False
        if brief.trajectory == "bg":
            _preflight_blueprint(job, vid, brief, jdir, bid)
            _stage(vid, "art director writing the painter's brief")
            brief.bg_prompt = craft_scene(brief, design_voice=getattr(ctx.grammar, "design_voice", None))
            try:
                _paint_scene_and_place(ctx, vid, variant, brief, bg, str(contact))
                painted = True
            except Exception as e:  # fall back to the layout-first way for this variant
                _log(job, f"{vid}: background-first failed ({str(e)[:80]}) — layout-first instead")
                brief.trajectory = variant.trajectory = "layout"

        # ── design system (grid, margins, type scale, rhythm, honest sizes), then
        #    hard failures (hidden or overlapping text) fixed, then the system again ──
        _stage(vid, "design system: grid, type scale, spacing")
        try:
            # an approved plan settled at planning time keeps the failures the LLM
            # could not fix then; only new ones are worth another fix call
            known = _settled_fails(jdir, cohort) if job.plans and brief.trajectory != "bg" else None
            for n in _settle_layout(brief, bid, known_fails=known):
                _log(job, f"{vid}: {n}")
            if job.plans and i < len(job.plans) and brief.trajectory != "bg":
                with _lock:  # the plan card shows the layout that was actually painted
                    job.plans[i].placements = [q.model_copy(deep=True) for q in brief.placements]
                    job.plans[i].bg_fields = [f.model_copy(deep=True) for f in brief.bg_fields or []]
        except Exception as e:  # the plan as drawn is still usable
            _log(job, f"{vid}: layout system skipped ({str(e)[:60]})")

        # ── WIREFRAME: the pieces, positioned on a plain canvas ──
        if not painted:
            _preflight_blueprint(job, vid, brief, jdir, bid)
        proof = jdir / f"{vid}_layout.png"
        _log(job, f"{vid}: wireframe — {len(brief.placements)} pieces on the blank canvas")
        render_layout(brief, proof, brand_id=bid, mode="proof")
        variant.layout_image = str(proof)  # every piece, transparent: the Studio's "layout" step
        _trail(
            job,
            "layout",
            f"{vid.split('_')[-1]}: wireframe ready",
            vid,
            str(proof),
            notes=[f"{p.kind}:{p.role}" for p in brief.placements],
        )

        # ── FILL: the image model paints the whole background from the wireframe ──
        if not painted:
            _log(job, f"{vid}: painting background from wireframe — bg_story: {(brief.bg_story or '')[:60]}")
        def capture_fill_request(prompt: str, reference: str) -> None:
            variant.fill_prompt = prompt
            variant.ref_image = reference
            variant.fill_model = config.image_model_label()

        if not painted:
            _stage(vid, "painting the background around the layout")
        ghosted: list[str] = []  # copy blocks whose lettering the painter painted
        try:
            if painted:
                raise _AlreadyPainted
            _, f_prompt, f_ref = fill_background(
                brief, bg, brand_id=bid, workdir=jdir, on_prepared=capture_fill_request
            )
            variant.fill_prompt = f_prompt
            variant.ref_image = f_ref
            variant.fill_error = ""
            ghosted = _painted_copy(job, vid, str(bg), brief, bid, jdir)
            if ghosted and config.image_profile()["reference"] == "full":
                ghosted = _refill_without_copy(job, vid, variant, brief, bg, bid, jdir, capture_fill_request, ghosted)
            _settle_copy(job, vid, str(bg), brief)
            for note in grounding.ground_callouts(str(bg), brief):
                _log(job, f"{vid}: {note}")
        except _AlreadyPainted:
            pass  # background-first: the scene is already on disk
        except Exception as e:
            variant.fill_error = str(e)[:500]
            _flat_field_fallback(job, vid, brief, bg, e)

        # ── the logo in the colourway that reads on the painting (a brand rule),
        #    then the readability pass (ink, colourway, small moves, outlines) ──
        _logo_colorway(job, vid, str(bg), brief, bid, contact)
        _readability_pass(job, vid, str(bg), brief, bid)

        # ── review on the painting (both trajectories): a vision judge compares
        #    the render with the plan and fixes placement and readability (move,
        #    resize, drop, text colour, pill fill), up to MAX_JUDGE_ROUNDS times;
        #    it also flags painted lettering and artefacts in the painting ──
        _stage(vid, "art director reviewing placement and readability")
        flags = _review(ctx, vid, str(bg), brief, str(contact))
        if ghosted:  # measured in code: the painting carries the copy's lettering
            flags = {**flags, "lettering": True}
        _readability_pass(job, vid, str(bg), brief, bid)
        reason = _repaint_reason(flags)
        if reason:  # once: a clean scene with no reference, the pieces placed on it
            try:
                flags = _repaint_clean(ctx, vid, variant, brief, bg, str(contact), reason)
            except Exception as e:  # the first painting is still usable
                _log(job, f"{vid}: repaint failed ({str(e)[:80]}) — keeping the first painting")
        with _lock:
            review_flags[vid] = flags

        # ── composite: generated image at the bottom, real pieces on top ──
        img = jdir / f"{vid}_design.png"
        _stage(vid, "composing")
        render_composite(str(bg), brief, img, brand_id=bid)
        variant.image = str(img)
        variant.history = [str(bg)]
        _trail(
            job,
            "compose",
            f"{vid.split('_')[-1]}: background painted + pieces placed ({cohort.name})",
            vid,
            str(img),
            notes=[cohort.idea[:64], brief.copy.headline],
        )
        variant.reports = []
        variant.best_report = None
        variant.status = "done"
        with _lock:
            store.save_job(bid, job)
        return variant

    # parallel layout+fill — publish each variant the moment it lands
    with ThreadPoolExecutor(max_workers=max(1, n_var)) as pool:
        futs = {pool.submit(run_variant, i, c): i for i, c in enumerate(cohorts)}
        done_map: dict[int, Variant] = {}
        for fut in as_completed(futs):
            i = futs[fut]
            try:
                done_map[i] = fut.result()
            except Exception as e:
                _log(job, f"v{i + 1} failed: " + " | ".join(traceback.format_exc().strip().splitlines()[-3:])[:300])
                done_map[i] = Variant(id=f"{job.id}_v{i + 1}", status="failed", prompt=str(e))
            with _lock:
                job.variants = [done_map[k] for k in sorted(done_map)]
                store.save_job(bid, job)

    variants = [done_map[k] for k in sorted(done_map)]
    job.variants = variants
    ok = [v for v in variants if v.image and v.brief and v.brief.placements]
    if not ok:
        job.status = "failed"
        job.error = "all variants failed to compose"
        store.save_job(bid, job)
        return job

    job.status = "selecting"
    from .layout.pick import pick_winner

    winner, why = pick_winner(ok, use_case=job.use_case, flags=review_flags)
    job.selected = winner.id
    _log(job, f"selected {winner.id} ({winner.trajectory}-first) — {why[:120]}")
    if len({v.trajectory for v in ok}) > 1 and not why.startswith("judge unavailable"):
        record_trajectory_result(bid, [v.trajectory for v in ok], winner.trajectory)
    _trail(job, "select", f"winner: {winner.brief.story[:48] if winner.brief else winner.id}", winner.id, winner.image)

    # ── MANIFEST: bg raster + live layers — built instantly, nothing to strip ──
    job.status = "delivering"
    bg = winner.history[0] if winner.history else str(jdir / f"{winner.id}_bg.png")
    manifest = build_manifest(bid, job.id, winner.id, bg, winner.brief)
    manifest_path = jdir / "manifest.json"
    _write_atomic(manifest_path, manifest.model_dump_json(indent=2))
    job.edits = [
        EditDraft(
            id="generated",
            parent="",
            instruction=job.use_case,
            kind="generate",
            image=winner.image,
            manifest=str(manifest_path),
            status="done",
            created=time.time(),
            notes=[f"winner {winner.id}", f"score {winner.best_report.score if winner.best_report else ''}", f"{len(manifest.layers)} layers (bg + pieces — separated)"],
        )
    ]
    job.status = "done"
    _log(job, f"done in {time.time() - t0:.1f}s — background + {len(manifest.layers) - 1} live layers, no strip needed")
    _trail(job, "manifest", f"editable canvas: {len(manifest.layers)} layers", winner.id, winner.image, notes=[f"{l.type}:{l.role}" for l in manifest.layers])
    with _lock:
        store.save_job(bid, job)
    try:
        ensure_variant_drafts(bid, job.id)
    except Exception as e:  # the winner stays editable even if a variant manifest fails
        _log(job, f"variant drafts skipped ({str(e)[:60]})")
    return job


def finalize_job(brand_id: str, job_id: str, force: bool = False):
    """(compat) the manifest is built inline now — rebuild only if missing."""
    with _flock(f"{brand_id}:{job_id}"):
        job = store.load_job(brand_id, job_id)
        if not job:
            return
        if job.status not in ("done", "failed"):
            return  # a run is live — never clobber its state with a stale snapshot
        gen = next((e for e in job.edits if e.id == "generated"), None)
        if gen and gen.manifest and Path(gen.manifest).exists() and not force:
            return
        winner = next((v for v in job.variants if v.id == job.selected), None) or (job.variants[0] if job.variants else None)
        if not winner or not winner.image or not winner.brief:
            return
        jdir = store.job_dir(brand_id, job.id)
        bg = winner.history[0] if winner.history else str(jdir / f"{winner.id}_bg.png")
        if not Path(bg).exists():
            bg = winner.image
        manifest = build_manifest(brand_id, job.id, winner.id, bg, winner.brief)
        manifest_path = jdir / "manifest.json"
        manifest_path.write_text(manifest.model_dump_json(indent=2))
        if gen:
            gen.manifest = str(manifest_path)
        else:
            job.edits.insert(
                0,
                EditDraft(
                    id="generated",
                    parent="",
                    instruction=job.use_case,
                    kind="generate",
                    image=winner.image,
                    manifest=str(manifest_path),
                    status="done",
                    created=time.time(),
                ),
            )
        with _lock:
            store.save_job(brand_id, job)


def ensure_finalized(brand_id: str, job_id: str) -> None:
    """Make the editable canvas ready (compat no-op when the manifest exists)."""
    job = store.load_job(brand_id, job_id)
    if not job:
        return
    gen = next((e for e in job.edits if e.id == "generated"), None)
    if gen and gen.manifest and Path(gen.manifest).exists():
        return
    finalize_job(brand_id, job_id)


def run_full(brand_id: str, use_case: str, ratio: str = "1:1", folder: str = "") -> Job:
    job = create_job(brand_id, use_case, ratio, folder=folder)
    return run_job(job.id, brand_id, ratio)


def _flat_field_fallback(job: Job, vid: str, brief: Brief, bg: Path, err: Exception) -> None:
    """Every painter failed. A plan with colour fields ships them as a flat
    fill; with none there is nothing to ship but a blank canvas, so the
    variant fails with the painter's error."""
    if not brief.bg_fields:
        _log(job, f"{vid}: fill failed ({str(err)[:80]}) — no colour fields to fall back on")
        raise RuntimeError(f"no painting: every painter failed ({str(err)[:200]})") from err
    _log(job, f"{vid}: fill failed ({str(err)[:80]}) — flat field fallback")
    W, H = _brief_size(brief)
    im = Image.new("RGB", (W, H), (255, 255, 255))
    d = ImageDraw.Draw(im)
    for f in brief.bg_fields:
        x, y, w, h = _rect_px(f.rect, W, H)
        d.rectangle([x, y, x + w, y + h], fill=_field_fill(f))
    im.save(bg)


def _preflight_blueprint(job: Job, vid: str, brief: Brief, jdir: Path, bid: str) -> None:
    """Render and critique the spatial blueprint before expensive image painting."""
    try:
        bp_path = jdir / f"{vid}_blueprint.png"
        render_blueprint(brief, bp_path, brand_id=bid, for_critic=True)
        verdict = critique_blueprint(str(bp_path), brief)
        if not verdict.get("ok", True):
            issues = "; ".join(verdict.get("issues") or [])
            fixes = "; ".join(verdict.get("fixes") or [])
            tag = "fusion mismatch" if verdict.get("fusion_mismatch") else "blueprint issue"
            _log(job, f"{vid}: pre-paint {tag}: {issues}" + (f" (fix: {fixes})" if fixes else ""))
    except Exception as e:  # noqa: BLE001 - preflight critique must never block painting
        _log(job, f"{vid}: blueprint preflight skipped ({str(e)[:60]})")


def _resolve_subject_refs(brand_id: str, refs: list[str] | None) -> list[str]:
    """Resolve product/subject references (file paths or catalog asset IDs) to existing raster paths."""
    out: list[str] = []
    for r in refs or []:
        if not r:
            continue
        p = Path(r)
        if p.exists():
            out.append(str(p))
            continue
        if brand_id:
            a = store.get_asset(brand_id, r)
            ap = getattr(a, "png", None) or getattr(a, "path", None) if a else None
            if ap and Path(ap).exists():
                out.append(str(ap))
    return out


def _paint_scene_and_place(ctx, vid: str, variant: Variant, brief: Brief, bg: Path, contact: str) -> str:
    """Background-first: paint the strategy-led scene (with optional product subject
    references), then set the layout on it (vision art director, or the
    calm-area search). Raises when the painting fails; returns how it was placed."""
    from .compose.bgfirst import scene_prompt
    from .compose.fill import _size_str
    from .layout import grounding, onbg

    prompt = scene_prompt(brief, ctx.grammar, brand_id=ctx.bid)
    subject_paths = _resolve_subject_refs(ctx.bid, brief.subject_refs)
    ctx.stage(vid, "painting the scene")
    Path(bg).write_bytes(llm.generate_image(prompt, ref_paths=subject_paths or None, size=_size_str(brief.ratio)))
    variant.fill_prompt, variant.ref_image = prompt, (subject_paths[0] if subject_paths else "")
    variant.fill_model = config.image_model_label()
    ctx.stage(vid, "art director placing the design on the painting")
    placed, how = None, "calm-area search"
    try:
        placed = onbg.vision_place(str(bg), brief, store.load_catalog(ctx.bid), sheet=contact)
        how = "vision art director" if placed else how
    except Exception as e:  # the calm-area search still places it
        _log(ctx.job, f"{vid}: vision layout skipped ({str(e)[:60]})")
    brief.placements = placed or onbg.place(str(bg), brief)
    for note in grounding.ground_callouts(str(bg), brief):
        _log(ctx.job, f"{vid}: {note}")
    _log(ctx.job, f"{vid}: background-first — scene painted ({brief.trend or 'no trend'}), layout set on it by the {how}")
    return how


def _logo_colorway(job: Job, vid: str, bg: str, brief: Brief, bid: str, contact: Path | str) -> None:
    """Each logo in the colourway that reads on the painting (a brand rule)."""
    try:
        from .compose.backing import fit_logo_colorway

        swaps = fit_logo_colorway(bg, brief, store.load_catalog(bid))
        for n in swaps:
            _log(job, f"{vid}: {n}")
        if swaps:  # redraw the selected-assets sheet with the colourway that ships
            build_contact_sheet(bid, brief, Path(contact))
    except Exception as e:  # measurement must never sink the variant
        _log(job, f"{vid}: logo colourway check skipped ({str(e)[:60]})")


def _painted_copy(job: Job, vid: str, bg: str, brief: Brief, bid: str, jdir: Path) -> list[str]:
    """Copy blocks whose lettering the painter painted (compose.ghost). Never raises."""
    from .compose.ghost import painted_copy

    try:
        found = painted_copy(bg, brief, brand_id=bid, workdir=jdir)
    except Exception as e:  # the painting is still usable; the review still looks
        _log(job, f"{vid}: painted-copy check skipped ({str(e)[:80]})")
        return []
    if found:
        _log(job, f"{vid}: the painting carries the copy's lettering ({', '.join(found)})")
    return found


def _refill_without_copy(job: Job, vid: str, variant: Variant, brief: Brief, bg: Path, bid: str, jdir: Path,
                         capture, ghosted: list[str]) -> list[str]:
    """The full-layout painter copied the copy: paint again, layout-first, with
    the art-only reference (no copy shown). Keeps the first painting when that
    fails. Returns what is still painted."""
    _log(job, f"{vid}: painting again with the art-only reference (the copy is not shown)")
    try:
        _, f_prompt, f_ref = fill_background(brief, bg, brand_id=bid, workdir=jdir, on_prepared=capture,
                                             reference="art")
    except Exception as e:  # the first painting stays; the clean repaint after review handles it
        _log(job, f"{vid}: art-only repaint failed ({str(e)[:80]})")
        return ghosted
    variant.fill_prompt, variant.ref_image = f_prompt, f_ref
    return _painted_copy(job, vid, str(bg), brief, bid, jdir)


def _settle_copy(job: Job, vid: str, bg: str, brief: Brief) -> list[str]:
    """Layout-first: copy the painter covered with busy detail moves as one
    block to calm open paint (onbg.settle_copy). Never raises."""
    from .layout.onbg import settle_copy

    try:
        notes = settle_copy(bg, brief)
    except Exception as e:  # the layout as planned is still usable
        _log(job, f"{vid}: copy check skipped ({str(e)[:80]})")
        return []
    for n in notes:
        _log(job, f"{vid}: {n}")
    return notes


def _readability_fn():
    """compose.readable.enforce_readability, or None while that module is missing."""
    import importlib
    import importlib.util

    name = f"{__package__}.compose.readable"
    if importlib.util.find_spec(name) is None:
        return None
    return importlib.import_module(name).enforce_readability


def _readability_pass(job: Job, vid: str, bg: str, brief: Brief, bid: str) -> list[str]:
    """Make every piece read on the painting (may reshape the painting's tone
    in place and adjust ink, colourway, small moves, outlines). Never raises."""
    try:
        fn = _readability_fn()
        if fn is None:
            return []
        notes = list(fn(bg, brief, store.load_catalog(bid), list(brief.palette or [])) or [])
    except Exception as e:  # the design as it stands is still usable
        _log(job, f"{vid}: readability skipped ({str(e)[:80]})")
        return []
    for n in notes:
        _log(job, f"{vid}: {n}")
    return notes


def _review(ctx, vid: str, bg: str, brief: Brief, contact: str, rounds: int | None = None) -> dict:
    """The vision review (placement + readability); its painting flags."""
    from .layout.refine import refine

    draw = lambda b, br, out: render_composite(b, br, out, brand_id=ctx.bid)  # noqa: E731
    try:
        if brief.trajectory == "bg" and config.LAYOUT_JUDGE == "rubric":
            notes = rubric_review(bg, brief, store.load_catalog(ctx.bid), ctx.jdir, vid, render=draw, rounds=rounds)
        else:
            notes = refine(
                bg, brief, store.load_catalog(ctx.bid), ctx.jdir, vid, brief.trajectory or "layout",
                render=draw, sheet=contact, rounds=rounds,
            )
    except Exception as e:  # the placement as it stands is still usable
        _log(ctx.job, f"{vid}: placement review skipped ({str(e)[:60]})")
        return {}
    for n in notes:
        _log(ctx.job, f"{vid}: {n}")
    gaps = getattr(ctx, "paint_gaps", None)
    if isinstance(gaps, dict):  # what the painting missed of the plan, for a repaint
        gaps[vid] = list(getattr(notes, "paint_gaps", []) or [])
    return dict(getattr(notes, "flags", {}) or {})


REPAINT_REASONS = {"lettering": "lettering", "artefacts": "artefacts", "shows_scene": "the painting missing the plan"}


def _repaint_reason(flags: dict | None) -> str:
    """Why a reviewed painting must be painted again ("" when it is clean)."""
    return ", ".join(label for k, label in REPAINT_REASONS.items() if (flags or {}).get(k))


def _with_plan_gaps(bg_prompt: str, gaps: list[str]) -> str:
    """The painter's prompt plus what the first painting missed of the plan."""
    if not gaps:
        return bg_prompt
    return f"{bg_prompt.rstrip()} Paint it exactly as planned; the last painting missed this: {' '.join(gaps)}"


def _repaint_clean(ctx, vid: str, variant: Variant, brief: Brief, bg: Path, contact: str, reason: str) -> dict:
    """Paint a flagged variant again, once: background-first with no reference,
    the pieces placed on the new scene, then logo colourway, readability and
    one review round. Returns the new review's flags; raises when painting fails."""
    _log(ctx.job, f"{vid}: repaint — the review found {reason} in the painting; "
                  "painting a clean scene background-first, no reference")
    ctx.stage(vid, "repainting a clean scene")
    gaps = (getattr(ctx, "paint_gaps", None) or {}).get(vid) or []
    if gaps:
        _log(ctx.job, f"{vid}: repaint told what it missed: {' | '.join(gaps)[:200]}")
    planned = brief.bg_prompt
    brief.bg_prompt = _with_plan_gaps(planned, gaps)
    try:
        _paint_scene_and_place(ctx, vid, variant, brief, bg, contact)
    finally:
        brief.bg_prompt = planned
    brief.trajectory = variant.trajectory = "bg"
    variant.fill_error = ""
    try:
        for n in _settle_layout(brief, ctx.bid):
            _log(ctx.job, f"{vid}: {n}")
    except Exception as e:  # the placement on the painting is still usable
        _log(ctx.job, f"{vid}: layout system skipped ({str(e)[:60]})")
    _logo_colorway(ctx.job, vid, str(bg), brief, ctx.bid, contact)
    _readability_pass(ctx.job, vid, str(bg), brief, ctx.bid)
    flags = _review(ctx, vid, str(bg), brief, contact, rounds=1)
    _readability_pass(ctx.job, vid, str(bg), brief, ctx.bid)
    return flags


class _AlreadyPainted(Exception):
    """Background-first variants arrive at the fill step with their scene done."""


def record_trajectory_result(brand_id: str, entered: list[str], winner: str) -> dict:
    """Tally runs and wins per trajectory (only when the judge actually chose
    between both) — the evidence for which way to make this brand's designs."""
    import json

    path = config.brand_dir(brand_id) / "trajectory_stats.json"
    stats = json.loads(path.read_text()) if path.exists() else {}
    for t in set(entered):
        stats.setdefault(t, {"runs": 0, "wins": 0})["runs"] += 1
    stats.setdefault(winner, {"runs": 0, "wins": 0})["wins"] += 1
    path.write_text(json.dumps(stats, indent=1))
    return stats


def variant_draft_id(variant_id: str) -> str:
    """job_x_v2 -> v2: the draft that edits start from for that variant."""
    return variant_id.rsplit("_", 1)[-1]


def ensure_variant_drafts(brand_id: str, job_id: str) -> None:
    """Every finished variant gets its own editable draft (layers manifest), so
    any variant can be iterated on — not only the winner. Idempotent."""
    with _flock(f"{brand_id}:{job_id}"):
        job = store.load_job(brand_id, job_id)
        if not job or job.status not in ("done", "failed"):
            return
        have = {e.id for e in job.edits}
        jdir = store.job_dir(brand_id, job.id)
        added = False
        for v in job.variants:
            did = variant_draft_id(v.id)
            if did in have or v.status != "done" or not v.image or not v.brief:
                continue
            bg = v.history[0] if v.history else v.image
            manifest = build_manifest(brand_id, job.id, v.id, bg, v.brief)
            mpath = jdir / "edits" / did / "manifest.json"
            mpath.parent.mkdir(parents=True, exist_ok=True)
            _write_atomic(mpath, manifest.model_dump_json(indent=2))
            job.edits.append(EditDraft(
                id=did, parent="", instruction=f"variant {did}" + (" (winner)" if v.id == job.selected else ""),
                kind="variant", image=v.image, manifest=str(mpath), status="done", created=time.time(),
                notes=[f"{len(manifest.layers)} layers (bg + pieces — separated)"],
            ))
            added = True
        if added:
            with _lock:
                store.save_job(brand_id, job)
