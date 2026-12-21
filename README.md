# Crux — Agentic Image Editor

**GetCrux hackathon entry** — turns a *brand kit + use case* into judged ad variants and an
**editable layered canvas**, with a **layout-first** pipeline: the reasoning model places
real text/elements/shapes on a blank canvas (positioned → judged → perfected), the image
model only paints the background in the blank space (colour-controlled), and the two are
composited in code — **background separable from every element on top**.

Judging priority (per brief): **output quality > code understanding / system design > speed & features > UI/UX > presentation.**
The architecture below is built around that order — a strict layout judge and
deterministic colour-contract code first, features second.

### Example: reference mode (Headspace)

Brand kit (the Headspace logo in two colourways, palette, type) plus one style
reference dropped in chat ("Use as style reference"): screenshots of Headspace's
own posts and website. The agent learns the reference's design language (flat
rounded shapes, colour fields, calm characters, space), not its words or artwork,
and the brand stays exact: the real logo and live text are placed by code. Gemini
planned, Cloudflare FLUX.2 klein painted.

| Brief | Style reference | Layout | Painted background | Final, layered |
|---|---|---|---|---|
| **A** "Wind down tonight" | <img src="frontend/public/workflow/examples/headspace-a-reference.jpg" width="200"> | <img src="frontend/public/workflow/examples/headspace-a-layout.png" width="150"> | <img src="frontend/public/workflow/examples/headspace-a-background.jpg" width="150"> | <img src="frontend/public/workflow/examples/headspace-a-final.jpg" width="150"> |
| **B** "Breathe into stress" | <img src="frontend/public/workflow/examples/headspace-b-reference.jpg" width="200"> | <img src="frontend/public/workflow/examples/headspace-b-layout.png" width="150"> | <img src="frontend/public/workflow/examples/headspace-b-background.jpg" width="150"> | <img src="frontend/public/workflow/examples/headspace-b-final.jpg" width="150"> |

In B the review found garbled lettering in the first painting and repainted it
background-first. The full walkthrough is on the `/workflow` page. Illustrative,
independently made examples, not official campaigns; the logo is the public-domain
Headspace logo from Wikimedia Commons, and the references are screenshots of
Headspace's own posts, used only as style input.

---

## Quick start (3 commands)

```bash
# 1. backend  (Python 3.11+, keys in backend/.env — see docs/SETUP.md)
cd backend && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
echo "LITELLM_KEY=...  CF_ACCOUNT_ID=...  CF_KEY=..." > .env
nohup .venv/bin/python ../workspace/serve.py > /tmp/crux-server.log 2>&1 &

# 2. frontend (Node 20+)
cd frontend && npm install && npm run dev

# 3. open → http://localhost:5173  (ingest any brand kit — see docs/SETUP.md §4; images not shipped)
```

Full setup, API keys, and troubleshooting: **[docs/SETUP.md](docs/SETUP.md)**.
Judge walkthrough (10 min script): **[docs/USAGE.md](docs/USAGE.md)**.
Architecture & design decisions: **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)**.
Technical workflow overview: **[docs/WORKFLOW.md](docs/WORKFLOW.md)**.
Hackathon challenge brief: **[PDF](docs/getcrux-ai-hackathon-challenge-brief.pdf)** · [UI screenshot](docs/ui.png).
Earlier pipeline test report: **[docs/TESTING.md](docs/TESTING.md)** (pre layout-first).

---

## What it does

1. **Ingest** a brand kit (Xero: 90 assets, 6 asset classes) → indexed catalog with
   quality / colour / use-case / mismatch / brand-rule metadata + extracted grammar
   (colours, typography, recipes, lexicon, techniques) + font identification — and
   **layout-first classification**: every asset is an `element` (placeable: logos,
   charms, icons, shapes, UI cards — often in several **colourways** grouped together)
   or a `reference` (full images/scenes → inspiration + palette examples only).
2. **Plan** — a creative-director LLM designs each variant (in parallel) from the
   user's request verbatim, the brand kit and the real asset pool, with full creative
   freedom inside the brand and what the user asked for: concept, exact copy with font
   colours, placed brand assets, shapes, and its own prompt for the painter. No fixed
   composition templates, no rule-based fallback planner.
3. **Typeset + check** (`layout/system.py`, `layout/judge.py`) — code keeps the
   planner's positions, sizes and weights, fits text to its box (never under a
   phone-readable floor), keeps it in the 6% safe area, hugs CTA pills to their labels,
   and never blows a raster up. Collisions (text on text, art on lettering, art stacked
   on art, anything on the logo) go to the reasoning model to fix.
4. **Paint** — layout-first: the image model paints the full scene behind the layout
   reference; background-first: it paints the scene, then a vision model places the
   pieces on it. The painter is told to draw no text, logos or brand characters.
5. **Review** — the logo takes the colourway that reads on the painting; then a vision
   judge compares the render with the plan and fixes placement and readability (move,
   resize or drop art, move copy blocks, recolour a text's ink or a pill's fill, switch
   the logo's colourway), up to two rounds. A vision judge ranks the variants to pick
   the winner.
6. **Deliver** the winner manifest instantly — **separation by construction**:
   background raster + shape layers + image layers + text layers. Nothing was ever
   baked and stripped back out. **Edit** forever: text edits patch layers instantly,
   visual edits repaint the background only, asset-adds place catalog elements,
   instructions can move/resize layers (CTA pill rides with its label). Previous jobs
   stay editable.

### The fidelity guarantee (why the output looks like the brand)

| Rule | Enforcement |
|------|-------------|
| Text is **always** exact live layers in the brand font (garbled model text is impossible — the model never draws text) | `layout/canvas.py` + `fidelity/manifest.py` — placed at planned rects, fitted with real font metrics |
| Logo/elements are **exact brand assets** (the logo's colourway follows the painted pixels) | `ingest/groups.py` colourway groups + `compose/backing.py::fit_logo_colorway` |
| Text readability — judged on the painted image | `layout/refine.py` review: palette recolour of ink or pill, or a move (≤ 2 rounds) |
| Background is separable from every element | fill paints blank space only (keep-out mask) · pieces composited on top in code · manifest layers ARE the pieces |

Models propose; **code enforces**.

---

## Architecture (short)

```
Brand kit ─ingest─▶ catalog (element|reference, colourway groups) + grammar + fonts
                       │
prompt ─▶ creative director LLM per variant (request verbatim + brand kit + assets)
                       │
       N designs (copy, placements, scene prompt) ── parallel variants
                       │
       typeset + collision check (code; reasoning model fixes collisions)
                       │
       paint: layout reference → full scene  |  scene first → vision places pieces
                       │
       logo colourway ─ review (vision: placement + readability, ≤ 2 rounds)
                       │
       composite (live pieces on top)
                       │
       winner ─▶ manifest (bg raster + shape + image + text layers)
                       │
       Konva canvas ─ classify_edit (agent + read_asset) ─▶ 9 ops (draft chain)
```

| Model | Role |
|-------|------|
| LiteLLM gateway — `open-fast` (default text; `pro` alias) | design concepts, copy, placements (T=0.85), edit classification |
| LiteLLM — `kimi-latest` (vision) | post-fill readability judge (palette + `bg_tone` guard) |
| Fal.ai — Seedream 5.0 Lite Edit (default image model) | background fills from a layout reference; exact text and brand elements are composited as separate layers |
| Cloudflare Workers AI — FLUX.2 klein (free) | `IMAGE_BACKEND=cloudflare`: one reference (a text-free colour-field map), exact size, several accounts rotate on quota |
| NVIDIA NIM (free) | `LLM_TEXT_BACKEND=nvidia`: text/planning → nemotron-3-ultra (reasoning), vision/judges/edit agent → nemotron-3.5-super-vl (thinking off); text falls back to inkling-2-mini, minimax-m3.1-flash, glm-5.3-flash and the small, fast nemotron-3.5-lightning, vision to inkling-2-mini, then minimax-m3.1-flash (`NVIDIA_TEXT_MODELS` / `NVIDIA_VISION_MODELS`, comma-separated). A model that errors, hangs, answers `DEGRADED` or replies unusably hands over to the next, and outages are skipped by later calls for the cooldown; each later model keeps `NVIDIA_MODEL_RESERVE_S` (90, at most a quarter of the deadline; all later models together at most half) of the call's `NVIDIA_CALL_DEADLINE_S` (480), so a hung first model cannot starve the chain. Vision fails over fast: a model with an outage is skipped for `NVIDIA_MODEL_COOLDOWN_S` (300), the chain gives up after `NVIDIA_VISION_DEADLINE_S` (120), then Cloudflare vision (`CF_LLM_VISION_MODEL`) answers when CF credentials are set. The OpenAI key is used for images only |
| Cloudflare Workers AI (free plan) | `LLM_TEXT_BACKEND=cloudflare`: text → `CF_LLM_TEXT_MODEL` (llama-3.3-70b), vision and judges → `CF_LLM_VISION_MODEL` (llama-4-scout), the chat agent → `CF_LLM_AGENT_MODEL` (qwen3.8-27b through the OpenAI-compatible `/ai/v1` endpoint; llama-4-scout writes tool calls as text). GLM-5.3, DeepSeek and inkling need a paid Workers plan. The free plan has a daily allowance (10,000 neurons): when it is used up (or Cloudflare fails), text and vision fall back to NVIDIA if its keys are set, and a style reference that could not be read is flagged on the plan card |
| Google Gemini (AI Studio key) | `GOOGLE_GENAI_KEY` (or `GEMINI_KEY`). A fallback provider: text, vision and the chat agent go through `LLM_FALLBACKS` (default `nvidia,gemini,cloudflare`) after `LLM_TEXT_BACKEND` when it cannot answer (down, out of quota, every model failed), skipping a provider without credentials. Models: `GEMINI_TEXT_MODEL`, `GEMINI_VISION_MODEL` and `GEMINI_AGENT_MODEL` (all gemini-3.5-flash-lite; set gemini-3.5-flash for more detailed image reading; the agent's tool calls go through Google's OpenAI-compatible endpoint). `LLM_TEXT_BACKEND=gemini` makes it the primary |

Details + module map + constraints: **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)**.

---

## Repo layout

```
backend/app/           FastAPI app — flow.py orchestrates the pipeline
  brief/               creative-director planner + placement validation helpers
  layout/              canvas renderer (wireframe proof/composite — tilt, none-paint) + optional perfect-loop judge
  compose/             fill.py (whole-scene background fill + colour fields)
  fidelity/            manifest builder, text fitting (typo, tolerant weights), preview composite
  ingest/              brand kit pipeline, quality indexing, fonts, element/reference groups
frontend/src/          React + Konva canvas (pages, components)
workspace/             runtime data (brand kits under assets/ — not shipped; jobs under brands/)
  serve.py             backend entrypoint (cwd-safe)
docs/                  SETUP · USAGE · ARCHITECTURE
DEMO.md                live demo script
```

Import convention (backend): root modules use single-dot imports (`from .models`);
subpackages use double-dot (`from ..models`).

---

## API (for scripting the judge flow)

```
GET/POST  /api/brands
POST      /api/brands/{bid}/ingest            {root}
GET       /api/brands/{bid}/tree|assets|rules
GET/POST  /api/brands/{bid}/jobs              {use_case, ratio, variants, folder}
POST      /api/brands/{bid}/jobs/{jid}/run    {ratio?} — executes the pipeline
GET       /api/brands/{bid}/jobs/{jid}
GET       /api/brands/{bid}/jobs/{jid}/manifest?draft=generated|edit-N
POST      /api/brands/{bid}/jobs/{jid}/edits  {parent, instruction}
GET       /api/brands/{bid}/refs/{asset_id}
```

UI routes: `/` brands · `/workflow` workflow and examples · `/b/:bid` assets · `/b/:bid/jobs` jobs panel ·
`/b/:bid/new` create · `/b/:bid/j/:jid` job trail + variants ·
`/b/:bid/j/:jid/e/:editId` editable canvas + instruction box.
