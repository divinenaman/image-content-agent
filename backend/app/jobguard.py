"""Who may change a job, and when.

Every claim (an edit starting, a run starting) is a check-and-set under the
job's lock (store.mutate_job), so two clicks never start two things on one job.
Startup recovery and the 'generated' draft backfill live here too.
"""
from __future__ import annotations

import json
import logging
import time
import uuid
from pathlib import Path

from . import store
from .models import EditDraft, Job

log = logging.getLogger("crux.jobs")

EDITABLE = ("done",)
RUNNABLE = ("done", "failed", "planned")
# statuses nothing is waiting in; any other status after a restart is a dead run
TERMINAL = ("done", "failed", "planned")
INTERRUPTED = "interrupted (server restart)"


class JobBusy(RuntimeError):
    """The job is running or editing; try again when it is done."""


class DraftMissing(ValueError):
    """The draft an edit starts from does not exist."""


def new_edit_id() -> str:
    return f"edit-{uuid.uuid4().hex[:8]}"


def claim_edit(brand_id: str, job_id: str, parent: str, instruction: str, kind: str = "") -> tuple[str, str]:
    """Atomically: the job must be done and the parent must exist; a running
    draft with a fresh unique id is added and the job is marked editing.
    Returns (edit_id, the status to restore when the edit ends)."""
    out: dict = {}

    def claim(job: Job) -> None:
        if job.status not in EDITABLE:
            raise JobBusy(f"the job is {job.status}; try again when it is done")
        if not any(e.id == parent for e in job.edits):
            raise DraftMissing(f"parent draft '{parent}' not found")
        taken = {e.id for e in job.edits}
        edit_id = new_edit_id()
        while edit_id in taken:
            edit_id = new_edit_id()
        out.update(edit_id=edit_id, prev=job.status)
        job.edits.append(EditDraft(id=edit_id, parent=parent, instruction=instruction, kind=kind,
                                   status="running", created=time.time()))
        job.status = "editing"

    if store.mutate_job(brand_id, job_id, claim) is None:
        raise KeyError(job_id)
    return out["edit_id"], out["prev"]


def claim_status(brand_id: str, job_id: str, allowed: tuple[str, ...], to: str) -> str:
    """Atomically move the job from one of `allowed` to `to`; returns the old status."""
    out: dict = {}

    def claim(job: Job) -> None:
        if job.status not in allowed:
            raise JobBusy(f"the job is {job.status}; try again when it is done")
        out["prev"] = job.status
        job.status = to

    if store.mutate_job(brand_id, job_id, claim) is None:
        raise KeyError(job_id)
    return out["prev"]


def fail_edit(brand_id: str, job_id: str, prev_status: str, error: str, edit_id: str = "") -> bool:
    """An edit died: its draft (or every running draft) fails and the job gets
    back the status it had before the edit claimed it. Returns whether any
    draft was marked failed."""
    marked: list[str] = []

    def apply(job: Job) -> None:
        for e in job.edits:
            if e.status == "running" and (not edit_id or e.id == edit_id):
                e.status, e.notes = "failed", [error]
                marked.append(e.id)
        if job.status == "editing":
            job.status = prev_status or "done"
        job.error = f"edit failed: {error}"
        job.log.append(f"edit error: {error}")

    store.mutate_job(brand_id, job_id, apply)
    return bool(marked)


def finish_edit(brand_id: str, job_id: str, edit_id: str, prev_status: str, **fields) -> EditDraft | None:
    """Merge only what the edit produced into the job as it is now."""
    out: dict = {}

    def apply(job: Job) -> None:
        draft = next((e for e in job.edits if e.id == edit_id), None)
        if draft is None:
            raise DraftMissing(f"draft {edit_id} vanished while it was being made")
        for k, v in fields.items():
            setattr(draft, k, v)
        if job.status == "editing":
            job.status = prev_status or "done"
        job.error = ""
        out["draft"] = draft

    store.mutate_job(brand_id, job_id, apply)
    return out.get("draft")


# ── startup ─────────────────────────────────────────────────────────────────
def recover_job(job: Job) -> bool:
    """A job left mid-flight by a restart: an edit fails (the job stays done),
    anything else fails. Returns whether anything changed."""
    changed = False
    for e in job.edits:
        if e.status in ("running", "pending"):
            e.status, e.notes = "failed", [INTERRUPTED]
            changed = True
    if job.status == "editing":
        job.status = "done"
        return True
    if job.status not in TERMINAL:
        job.status, job.error = "failed", INTERRUPTED
        job.log.append(INTERRUPTED)
        return True
    return changed


def generated_draft(brand_id: str, job: Job) -> EditDraft | None:
    """The 'generated' root draft an old job is missing, or None when it has
    one (or cannot have one yet)."""
    if job.status not in ("done", "failed") or any(e.id == "generated" for e in job.edits):
        return None
    mpath = store.job_path(brand_id, job.id) / "manifest.json"
    if not mpath.exists():
        return None
    sel = next((v for v in job.variants if v.id == job.selected), None)
    image = (sel.image if sel else "") or ""
    try:
        image = json.loads(mpath.read_text()).get("design_src") or image
    except (OSError, ValueError):
        log.warning("[%s] unreadable manifest %s; backfilling with the variant image", job.id, mpath, exc_info=True)
    return EditDraft(id="generated", parent="", instruction=job.use_case, kind="generate", image=image,
                     manifest=str(mpath), status="done", created=time.time(), notes=["backfilled editable canvas"])


def ensure_generated(brand_id: str, job_id: str) -> None:
    """Backfill the 'generated' draft; saves only when something changes."""
    job = store.load_job(brand_id, job_id)
    if job is None or generated_draft(brand_id, job) is None:
        return

    def apply(j: Job) -> None:
        draft = generated_draft(brand_id, j)
        if draft is not None:
            j.edits.insert(0, draft)

    store.mutate_job(brand_id, job_id, apply)


def startup_sweep() -> dict:
    """Fail what a restart interrupted and backfill old jobs' root drafts."""
    stats = {"recovered": 0, "backfilled": 0}
    for brand in store.list_brands():
        for job_id in store.iter_jobs(brand.id):
            try:
                _sweep_job(brand.id, job_id, stats)
            except Exception:
                log.warning("startup sweep skipped %s/%s", brand.id, job_id, exc_info=True)
    return stats


def _sweep_job(brand_id: str, job_id: str, stats: dict) -> None:
    job = store.load_job(brand_id, job_id)
    if job is None:
        return
    if recover_job(job.model_copy(deep=True)):
        store.mutate_job(brand_id, job_id, recover_job)
        stats["recovered"] += 1
        log.info("[%s] marked interrupted after restart", job_id)
    before = store.load_job(brand_id, job_id)
    if before is not None and generated_draft(brand_id, before) is not None:
        ensure_generated(brand_id, job_id)
        stats["backfilled"] += 1


def manifest_file(brand_id: str, job_id: str, draft: str) -> Path:
    """Where a draft's manifest lives (no folders are created)."""
    jdir = store.job_path(brand_id, job_id)
    if draft in ("", "generated"):
        return jdir / "manifest.json"
    return jdir / "edits" / draft / "manifest.json"
