"""User edits to a planned concept, applied before anything is painted.

The chat shows each planned variant (its idea, copy, scene and the brand
assets it places) and lets the user change it. An edit is

    {"variant": 0,                      # index into job.plans
     "name": "...", "image_plan": "...", "bg_prompt": "...", "composition": "...",
     "design_language": {"mood": "...", "typography": "...", "shapes": "...", "imagery": "..."},
     "texts":  {"3": "New headline"},  # placement index -> new text
     "assets": {"5": "asset_id" | ""}} # placement index -> another asset, "" removes it

Indices point at the plan's placements as the user saw them. Anything that does
not fit (unknown index, wrong kind, unknown asset) is rejected, never guessed.
"""
from __future__ import annotations

from ..models import Cohort, SlotFill
from .fastplan import DESIGN_LANGUAGE_KEYS

MAX_TEXT = 400
MAX_PROSE = 2000
COPY_ROLES = ("headline", "sub", "cta")


class PlanEditError(ValueError):
    """The edit does not fit the plan it was made for."""


def _index(key, placements, kind: str) -> int:
    try:
        i = int(key)
    except (TypeError, ValueError):
        raise PlanEditError(f"bad piece index {key!r}") from None
    if not 0 <= i < len(placements) or placements[i].kind != kind:
        raise PlanEditError(f"piece {i} is not a {kind} piece of this plan")
    return i


def _base(role: str) -> str:
    return role.split("_")[0].rstrip("0123456789")


def apply_edit(cohort: Cohort, edit: dict, asset_ids: set[str]) -> Cohort:
    """A new cohort with the edit applied; the original is left as it was."""
    out = cohort.model_copy(deep=True)
    for field, limit in (("name", 120), ("image_plan", MAX_PROSE), ("bg_prompt", MAX_PROSE), ("composition", MAX_PROSE)):
        if isinstance(edit.get(field), str):
            setattr(out, field, edit[field].strip()[:limit])
    if isinstance(edit.get("bg_prompt"), str):
        out.bg_story = out.bg_prompt  # the painter reads either
    if isinstance(edit.get("design_language"), dict):
        for k, v in edit["design_language"].items():
            if k not in DESIGN_LANGUAGE_KEYS:
                raise PlanEditError(f"unknown design-language field {k!r}")
            out.design_language = {**out.design_language, k: str(v).strip()[:MAX_PROSE]}

    for key, text in (edit.get("texts") or {}).items():
        i = _index(key, out.placements, "text")
        text = str(text).strip()[:MAX_TEXT]
        if not text:
            raise PlanEditError(f"piece {i} needs some text (remove the words, not the piece)")
        out.placements[i].content = text
        role = _base(out.placements[i].role)
        if role in COPY_ROLES:
            setattr(out.copy, role, text)

    removed: set[int] = set()
    for key, asset_id in (edit.get("assets") or {}).items():
        i = _index(key, out.placements, "image")
        asset_id = str(asset_id or "").strip()
        if not asset_id:
            removed.add(i)
        elif asset_id not in asset_ids:
            raise PlanEditError(f"unknown asset {asset_id!r}")
        else:
            out.placements[i].asset_id = asset_id
    out.placements = [p for i, p in enumerate(out.placements) if i not in removed]
    if not any(p.kind == "text" for p in out.placements):
        raise PlanEditError("a plan needs at least one text piece")
    out.slots = [SlotFill(role=p.role, asset_id=p.asset_id, why=_why(cohort, p.asset_id),
                          placement=f"{p.kind} at {[round(v, 2) for v in p.rect]}")
                 for p in out.placements if p.kind == "image" and p.asset_id]
    return out


def _why(cohort: Cohort, asset_id: str) -> str:
    """The planner's reason for an asset it picked; a swapped-in one is the user's."""
    return next((s.why for s in cohort.slots if s.asset_id == asset_id), "chosen by the user")


def apply_edits(plans: list[Cohort], edits: list[dict], asset_ids: set[str]) -> list[Cohort]:
    """All edits at once: every one must fit, or none is applied."""
    out = list(plans)
    for edit in edits or []:
        if not isinstance(edit, dict):
            raise PlanEditError("each edit is an object")
        try:
            k = int(edit.get("variant"))
        except (TypeError, ValueError):
            raise PlanEditError("each edit names its variant") from None
        if not 0 <= k < len(out):
            raise PlanEditError(f"there is no variant {k + 1}")
        out[k] = apply_edit(out[k], edit, asset_ids)
    return out
