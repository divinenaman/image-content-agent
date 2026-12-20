"""Canvas saves: the editor's whole manifest becomes a new child draft.

The saved manifest is re-rendered with the same compositor the pipeline uses,
so the draft's preview matches what the canvas shows.
"""
from __future__ import annotations

import logging
import time

from pydantic import ValidationError

from . import edits, jobguard, store
from .fidelity.render import bake_text_styles, render_composite
from .models import EditDraft, Job, Manifest

log = logging.getLogger("crux.manual")

SAVABLE = ("done", "editing")  # never while a run is rebuilding the job


class BadManifest(ValueError):
    """The body is not a manifest the renderer can draw."""


def parse_manifest(body: object) -> Manifest:
    if not isinstance(body, dict) or not isinstance(body.get("layers"), list):
        raise BadManifest("the manifest must be an object with a 'layers' list")
    try:
        return Manifest.model_validate(body)
    except ValidationError as e:
        raise BadManifest(f"invalid manifest: {e.errors()[0].get('msg', 'bad field')}") from e


def _stale_lines(m: Manifest) -> bool:
    """Text whose fitted lines no longer spell its copy (content was typed)."""
    for l in m.layers:
        if l.type != "text" or l.baked or not (l.content or "").strip():
            continue
        lines = (l.style or {}).get("lines")
        if not lines or " ".join(" ".join(lines).split()) != " ".join(l.content.split()):
            return True
    return False


def _render(m: Manifest, out_png) -> str:
    design = store.resolve_workspace_path(m.design_src or edits.design_path_of(m.model_dump()))
    if not design:
        raise BadManifest("the manifest has no background image")
    if _stale_lines(m):
        bake_text_styles(m)
    return render_composite(design, m, str(out_png))


def save_manual_draft(brand_id: str, job_id: str, parent: str, body: object) -> str:
    """Write `body` as a new child draft of `parent`; returns its id.
    Raises KeyError (no job), DraftMissing, JobBusy or BadManifest."""
    m = parse_manifest(body)
    job = store.load_job(brand_id, job_id)
    if job is None:
        raise KeyError(job_id)
    parent = parent or "generated"
    _check(job, parent)
    edit_id = jobguard.new_edit_id()
    edir = store.job_dir(brand_id, job_id) / "edits" / edit_id
    preview = _render(m, edir / "preview.png")
    mpath = edir / "manifest.json"
    edits.save_manifest(mpath, {**body, "layers": [l.model_dump() for l in m.layers]})
    draft = EditDraft(id=edit_id, parent=parent, instruction="manual edit", kind="manual", image=preview,
                      manifest=str(mpath), status="done", created=time.time(), notes=["saved from the canvas"])

    def record(j: Job) -> None:
        _check(j, parent)  # still true under the lock
        j.edits.append(draft)

    store.mutate_job(brand_id, job_id, record)
    log.info("[%s] manual draft %s saved from %s", job_id, edit_id, parent)
    return edit_id


def _check(job: Job, parent: str) -> None:
    if job.status not in SAVABLE:
        raise jobguard.JobBusy(f"the job is {job.status}; try again when it is done")
    if not any(e.id == parent for e in job.edits):
        raise jobguard.DraftMissing(f"draft '{parent}' not found")
