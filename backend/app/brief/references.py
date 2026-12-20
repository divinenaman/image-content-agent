"""A style reference the user dropped into the chat, read as a design recipe.

One vision call turns the image into the same shape as `recipes.json`
(format, name, device, layout, typography, colour, picture, why), with no
brand names and no copy, so the idea round can borrow its craft and never its
content.
"""
from __future__ import annotations

import logging

from .. import llm

log = logging.getLogger("crux.plan")

FORMATS = ("ad", "social", "infographic")
BASE_FIELDS = ("name", "device", "layout", "typography", "colour", "picture", "why")
FIELDS = {"name": 80, "device": 400, "layout": 500, "typography": 400, "colour": 400, "picture": 600,
          "composition": 400, "lighting": 400, "camera": 300, "texture": 300, "props": 300, "setting": 300,
          "mood": 200, "why": 300}

REFERENCE_SYSTEM = """You are a senior art director. The user gave this image as a STYLE reference for a new design for their brand. Read its design language so a designer can make something new that clearly belongs with it: not a replica, the same feel.
Describe concretely, as a photographer or illustrator would brief it:
- device: the idea that makes it work; layout: where each block sits; typography: the type treatment; colour: the palette and grade;
- picture: what the image shows and how it is rendered (photo, illustration, 3D...);
- composition: framing, crop, scale of the subject, where the eye goes, negative space;
- lighting: source, direction, hardness, colour temperature (e.g. hard on-camera flash, soft window light from the left, neon rim);
- camera: distance, angle, lens feel and focus (e.g. tight close-up, eye level, shallow focus, motion blur);
- texture: surface and finish (film grain, gloss, matte, noise, sharpness);
- props: the objects and materials in it; setting: the location and its surroundings; mood: the feeling in a few words.
Do not name any brand, product, person or logo, and do not quote any words written in the image.

Output ONLY JSON:
{"format": "ad"|"social"|"infographic", "name": "<2-5 words naming the recipe>", "device": str, "layout": str,
 "typography": str, "colour": str, "picture": str, "composition": str, "lighting": str, "camera": str,
 "texture": str, "props": str, "setting": str, "mood": str, "why": "<why it works, one line>"}"""


def clamp_reference(raw) -> dict:
    """The recipe keys only, as bounded strings; {} without a device or name."""
    if not isinstance(raw, dict):
        return {}
    out = {k: str(raw.get(k) or "").strip()[:n] for k, n in FIELDS.items()}
    out = {k: v for k, v in out.items() if v or k in BASE_FIELDS}  # the older recipe keys always present
    if not (out["name"] and out["device"]):
        return {}
    fmt = str(raw.get("format") or "").strip().lower()
    return {"format": fmt if fmt in FORMATS else "ad", **out}


def describe_reference(path: str) -> dict:
    """The reference image as a design recipe; {} when the call fails."""
    try:
        parts = [{"type": "text", "text": "The style reference."}, llm.img_part(path)]
        raw = llm.chat_vision(REFERENCE_SYSTEM, parts, model="pro", json_mode=True)
        return clamp_reference(llm.parse_json_reply(raw))
    except Exception as e:  # a reference is a boost, never a blocker
        log.warning("[plan] style reference unreadable (%s)", str(e)[:120])
        return {}
