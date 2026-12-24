"""Craft pass: one focused LLM call rewrites the planner's scene (bg_prompt) as
a rich painter's brief before a background-first painting.

The design step juggles copy, layout, assets and story in one answer, and its
scene often comes back thin ("a cosy minimalist room, flat vector, plenty of
negative space"). The text-to-video pipeline got intricate frames from a
separate brief reasoned for the look (medium, light, depth, scenery, optics)
that fed every image prompt; this is that step for an ad background. It keeps
the planner's hero, story, copy area and settings, and reasons the craft.
Failure or an empty answer keeps the planner's scene.
"""
from __future__ import annotations

import json
import logging

from .. import llm
from ..models import Brief

log = logging.getLogger("ica.plan")

CRAFT_SYSTEM = """You are the art director who briefs the painter for one social ad background.
You get the planner's scene, the copy area and what fills it (copy_ground), the design language, the palette and what the brand never does. Rewrite the scene as ONE rich, concrete painter's brief for a picture people stop scrolling for and look at twice.
Keep the planner's hero, story, copy area and every setting it names, at the same places. Keep the brand's colours, rendered in the scene's material. Keep to the brand's never list.
Reason each of these for THIS story and write them as flowing prose, no headings:
- moment: the instant the picture catches, the hero mid-action (opening, falling, melting, bursting, mid-leap) with a feeling the viewer reads; never objects arranged on a surface with nothing happening.
- medium: one look the painter knows by name with real material, depth and light (a soft 3D toy render, a claymation set, a paper-cut diorama, a felt-craft miniature, a film photograph of a built miniature, or what suits the story better), never flat vector: it reads as clip art beside the brand's real art. Then 3-5 visible signature details of that medium (surface texture, edge quality, how shadows fall), each with a limit.
- light: dramatic contrast, never flat even studio light: a strong key light from one side or behind with its colour and hardness, the deep shadows it casts, one coloured accent light.
- depth: foreground, middle and background, each with specific objects; one element overlaps the frame edge.
- detail: 8-12 small, specific story props and textures that reward a second look, each serving the story, in the brand's colours and the medium's material, all kept away from the copy area.
- optics: camera height, angle, lens feel and focus.
The copy area stays quiet and low in detail, a real part of the scene (the copy_ground), never a blank box. Write only what the picture shows, no reasons ("because", "to evoke", "feels premium" draw nothing). Say what is there, never what is not: a thing the brief names is a thing the painter tends to draw. Nothing that carries writing (signs, labels, screens with content, books with titles), no logos and no brand characters: the real ones are placed on top.
Answer JSON: {"bg_prompt": "<the brief, 150-230 words>"}"""


def craft_scene(brief: Brief, design_voice: dict | None = None) -> str:
    """The planner's scene as a rich painter's brief; the scene unchanged when
    there is none or the call fails."""
    scene = (brief.bg_prompt or "").strip()
    if not scene:
        return brief.bg_prompt or ""
    ask = {
        "scene": scene,
        "copy_zone": brief.copy_zone,
        "copy_ground": brief.copy_ground,
        "design_language": brief.design_language,
        "palette": brief.palette,
        "never": (design_voice or {}).get("never") or [],
    }
    try:
        reply = llm.chat_text(CRAFT_SYSTEM, json.dumps(ask, ensure_ascii=False), json_mode=True, temperature=0.7)
        crafted = " ".join(str(llm.parse_json_reply(reply).get("bg_prompt") or "").split())
    except Exception as e:  # noqa: BLE001 - the planner's scene still paints
        log.warning("craft pass skipped (%s); painting the planner's scene", str(e)[:120])
        return brief.bg_prompt
    if not crafted:
        log.warning("craft pass gave no brief; painting the planner's scene")
        return brief.bg_prompt
    log.info("craft pass: %s", crafted[:200])
    return crafted
