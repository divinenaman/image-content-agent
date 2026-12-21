# Image Content Agent: from brand kit to editable creative

Image Content Agent turns a campaign brief and a brand kit into image concepts whose layout,
copy, and brand assets remain editable after generation. Its defining choice is
to plan and render the foreground **before** generating pixels.

> **Models propose; code owns fidelity.** The image model creates a scene. The
> renderer owns the exact copy, placement, selected brand assets, and final layer
> structure.

## The pipeline at a glance

```text
Brief + brand kit
  → Ingest: assets, metadata, palette, typography, rules
  → Plan: creative director LLM per variant: concept, copy, placements, scene prompt
    (chat: the user approves the proposal, then reviews and edits the plans)
  → Proof: transparent PNG of the foreground at final positions (for the canvas)
  → Generate: background scene (layout-first: art-only reference or none;
    background-first: no reference, then the pieces are placed on the scene)
  → Readability pass, then review: vision judge fixes placement and readability
    (≤ 2 rounds) and flags painted lettering or artefacts (one clean repaint)
  → Composite: exact text + brand assets + shapes over the generated scene
  → Package: editable manifest and canvas
  → Edit: change copy, geometry, assets, or background independently
```

```mermaid
flowchart LR
    A["Brief + brand kit"] --> B["Ingest<br/>catalog · palette · rules"]
    B --> C["Plan<br/>copy · placements · contrast"]
    C --> D["Transparent proof<br/>text · assets · shapes"]
    D --> E["Image generation<br/>background scene"]
    E --> F["Deterministic composite<br/>exact foreground over scene"]
    F --> G["Layered manifest<br/>raster · image · shape · text"]
    G --> H["Canvas edit / export"]
```

## Stage inputs and outputs

| Stage | Input | Output | What stays deterministic |
|---|---|---|---|
| **Ingest** | Brand-kit images, vector marks, optional rules | Brand catalog, normalized assets, palette and metadata | Source asset identity and recorded metadata |
| **Plan** | User brief, brand catalog and rules | One or more concepts with copy, selected assets, rectangles, styles and background intent | Planned copy and layer geometry |
| **Proof** | Planned concept | Transparent PNG showing foreground at final positions | Text glyphs, font/color, asset pixels, shapes and z-order |
| **Generate** | Proof/reference plus scene prompt | Background image | The model controls generated pixels; it may echo reference details |
| **Composite** | Background plus plan | Final raster preview | Exact planned foreground is drawn by application code |
| **Package** | Plan and image paths | JSON manifest with editable layer records | Layer types, content, bounds, styles and asset references |
| **Edit** | Existing manifest and user instruction | Updated draft/manifest and preview | Supported text, image, shape and background operations are applied to their corresponding layers |

### Plan (the creative director)

One LLM call per variant, in parallel (`backend/app/brief/fastplan.py`). The
director gets the user's request verbatim, today's date, the brand kit (palette,
typography) and the pool of real brand assets, and has full creative freedom
inside the brand and what the user asked for. Words meant for the viewer (a line
the user wrote, offers, prices, codes, dates) go into the copy exactly; design
instructions (colours, fonts, style) stay instructions. An occasion in the
request (New Year, Diwali...) shows in the picture by default. Each variant gets a
different nudge (an angle) so parallel calls spread out; there are no fixed
composition templates and no rule-based fallback planner: an unusable answer is
asked again, then the variant is dropped.

**Design voice.** `Grammar.design_voice` records how the brand designs:
`expressiveness` (1 sober, Google-like .. 5 expressive, Spotify-like),
`signature_devices`, `rendering`, `composition_habits`, `type_attitude` and
`never`. One vision call over up to six brand images (`brief/voice.py`)
reads it at ingest, or at the first plan when it is missing; a failure leaves
it empty and planning goes on. The director starts from the brand's level,
moves it with the request (launch, festival, "bold" up; corporate, report
down; an explicit direction wins) and states it as `expressiveness:
{level, why}` (shown on the plan card). Levels 1-2 ask for restraint done with
craft; 4-5 for layered, intricate pictures. Every level asks for a crafted
picture, never a stock scene or a pale gradient.

The element pool (28) puts logos first, then the assets whose name, meaning
or tags share the most words with the request.

The only fixed rules are the ones the machinery needs: fractional rects, real
asset ids, no text-text overlap, and no lettering in the painted scene.

**Image profile.** `config.image_profile()` says what the image backend does
well: `trajectories` (the ways variants are made, alternated) and `reference`
(what a layout-first painting is sent). Cloudflare's small FLUX model:
`["bg"]`, `none`; gpt-image: `["layout", "bg"]`, `full` (the whole layout,
copy included, on mid grey: it paints the plate behind it); fal Seedream:
`["layout", "bg"]`, `art` (not yet tested with `full`). An `art` guide with
nothing on it (no logo, art or free shape: a brand with no kit) is not sent;
the painter gets the prompt alone, with the copy zone lines. The
env vars `TRAJECTORIES` (`layout,bg`) and `FILL_REFERENCE` (`none|art|full`)
override it when set.

**The painter's reference** (`compose/fill.py`). With `art`, the painter gets
`{vid}_bg_guide.png`: only the brand art and logo (and free decorative
shapes) at their final positions, flattened on white. It never shows text, a
shape that holds text (a CTA pill, a copy card) or a chart: models re-render
glyphs they are shown and paint empty buttons. There are no hazes, glows or
contact shadows either: models reproduced those soft blobs as spots. Copy zones
reach the painter as words only, one line per place, in the tone the ink needs
("At the top left: light copy sits there: keep it deep, even and
uncluttered"). With `none` (or a background-first failure that falls back to
layout-first on such a backend) the same layout-aware prompt is painted with
no image at all. The background-first scene prompt (`compose/bgfirst.py`)
also asks for the copy zone in the tone the copy's ink needs.

With `full` (experimental), the painter sees the whole layout as planned —
copy, pills, art and logo in their real colours — flattened on mid grey (white
copy on white would be invisible), and is asked for the clean background
**plate** behind it: never the shown letters, buttons, logo or art; under each
copy block the tone its colour needs; the subject around the copy, not under
it. No composition rule and no zone-by-zone tone lines (it sees the copy).
Copied lettering is caught in code (`compose/ghost.py`: the paint's edges
match the planned glyph outlines, or the lettering's area is far busier than
the paint around it). Then the variant is painted again with the `art`
reference; if that still carries lettering, the review's clean repaint
(background-first, no reference) follows. The check runs for every
layout-first painting.

The logo never stays under another piece: when every corner and short slide
is blocked, the design system takes the nearest clear spot of the safe area,
shrinking the logo to 70% at most before it would overlap
(`system._clear_spot`). The planner keeps the hero beside the copy and paints
nothing that exists to hold words; the idea critic scores a picture that needs
words, or a hero that must sit under the copy, at most 3 for paintability.

The planner's scene text is cleaned in code before any painter sees it
(`fill.clean_scene_text`): a sentence asking for lettering (quoted words,
"reading", "text", fonts, pt sizes) goes whole — told "no text" as well, the
painter painted the blank chips the words were meant for; what a calm area is
"for" goes ("for dark typography", "(behind 'Sale')"); pixel sizes go; a
palette name on the wrong hex is corrected. Layout-first prompts also drop the
planner's calm-zone sentences: the layout is fitted after planning, so they go
stale, and the measured zone lines (art) or the layout image (full) are the
truth.

Copy on its own filled pill or card adds no tone line (its backing is behind
the letters), and light and dark copy in one area get one "calm" line, never
two that contradict.

### Mechanical checks (code)

- Typesetting (`layout/system.py`): the planner's position, size and weight are
  kept; text is fitted to its box (never under a phone-readable floor), kept in
  the 6% safe area, stacked without overlap; a CTA pill hugs its label; a raster
  is never blown up past its pixels.
- Collisions (`layout/judge.py`): text over text, art over lettering (even one
  letter of a long headline), art stacked on art, anything on the logo. When one
  is left the reasoning model moves pieces (`fix_collisions`).
- Logo colourway (`compose/backing.py`): the logo takes the sibling (green,
  white...) that contrasts with the pixels painted under it.

Readability (`compose/readable.py`, when present) runs after the logo
colourway and again after the review: tone shaping under copy, ink, asset
colourway, small moves and outlines. No code paints scrims, cards or glows.

### Review (placement and readability)

After the background is painted (both trajectories), a vision judge compares the
render with the creative plan and the asset sheet, and fixes it, up to
`MAX_JUDGE_ROUNDS` (default 2) times (`backend/app/layout/refine.py`): move,
resize or drop art; move copy blocks (copy far apart is reviewed as separate
blocks; copy is locked in layout-first designs); recolour a text's ink or a
pill's fill (preferring the brand palette); switch the logo's colourway.
Without a judge, code recolours unreadable text only when `compose/readable.py`
is missing.

The judge also inspects the painting: `"lettering"` (painted letters, numbers
or sign-like marks) and `"artefacts"` (blobs, spots, smudges, halo patches, a
doubled copy of a placed asset). `refine()` returns its notes with these
first-round `flags`. A flagged variant is painted again **once**,
background-first with no reference (scene prompt, then the vision art director
places the pieces), followed by logo colourway, readability and one review
round; the job log records the repaint and why.

**Pick** (`layout/pick.py`): the vision judge scores every design 0-10 on idea,
distinctiveness, brand fit, craft and readability; the best total wins. A
design whose fill failed or whose final review flagged lettering or artefacts
never wins while a clean one exists.
The **Auto-fix placement** button on a chat card runs one more pass on that draft
(`POST /api/brands/{brand}/jobs/{job}/autofix` with `{parent, chat_id}`); the
result is a new child draft, and a repeat run is told which fixes did not fit.

## Typography presets

A brand has a default type preset (`backend/app/brief/typesets.py`), picked when
the brand is created or from the chat sidebar (`PATCH /api/brands/{brand}`
`{typeset}`); each proposal can pick another. Presets: brand fonts, poster
condensed (Anton), heavy grotesk (Archivo Black), editorial serif (DM Serif
Display), playful rounded (Fredoka), script pop (Archivo Black + Yellowtail),
vintage slab (Alfa Slab One). Fonts are fetched into `workspace/fonts` on first use.

The planner gets the preset as `type_system` and writes the result into each
text placement's style. Beyond font, weight, colour and alignment, a text
style can carry treatments that `backend/app/layout/typeset.py` draws:

| key | effect |
|---|---|
| `case` | upper / lower / title, applied when drawn (content stays as written) |
| `tracking` | letter spacing in em (-0.05 to 0.3) |
| `stroke`, `strokeWidth` | outline; with `color: "none"` the text is outline-only |
| `highlight` | a marker bar behind each line |
| `rotation` | tilt in degrees (±12) |
| `stack` | per-line styling for stacked display type: `[{text, font, weight, color, scale, case, rotation}]` |

The same layout (runs: one per line with exact size and offset) goes into the
manifest, so the editor draws display type exactly as the composite does.

## Charts (infographic data)

Numbers worth showing as a picture are drawn by code, never painted, so they
are exact. A chart is a shape placement with `style.shape = "chart"` and
`style.chart` (`backend/app/layout/charts.py`):

| type | fields |
|---|---|
| `donut` | `value` 0-100, `color`, `track`, `thickness` (its number goes in the ring as a text piece) |
| `progress` | `value` 0-100, `color`, `track` |
| `bars` | `values` [numbers], `colors`, `direction` vertical/horizontal |
| `dots` | `value` k of `total` n (≤ 40), `color`, `track` |

A chart with invalid numbers is dropped. Labels and values are separate text
pieces. The composite and the wireframe draw it; the manifest carries it as an
image layer rendered by the same code, with the spec in `style.chart`.

## Ideas before plans

`backend/app/brief/recipes.json` holds about 100 design recipes extracted from
reference boards (`backend/scripts/extract_recipes.py <folder>`): the visual
device, layout, type treatment, colour strategy and what the picture does, with
no brand names or copy. Before planning, one call pitches about 8 concepts from
a sample of recipes in the request's format (infographic, or ad and social).
A separate critic call (`brief/critic.py`, temperature 0.2) scores each idea
1-10 on originality, brand fit, request fit, paintability and visual craft;
the top n by total are planned (ties go to the idea least like those already
chosen; the scores are logged). If the critic fails, the pitch's own `chosen`
order is used. Each variant is planned from its concept (`assigned_concept`).

**User style references.** In the chat composer, "Use as style reference"
uploads images with `as_reference=true` to `POST …/chats/{chat}/upload`: they
are checked as PNG/JPEG/WebP under the upload cap, saved under
`chats/refs/<chat>/` with a fresh id (never in the brand catalog) and shown
as chips until used (`DELETE …/chats/{chat}/refs/{ref}` removes one, at most
4 pending). Approving a proposal takes them: each is described once by a
vision call (`brief/references.py`) as its design language: the recipe shape
plus composition, lighting, camera and focus, texture, props, setting and
mood, without brand names or the words in it. The idea round gets them first,
marked `user_reference`, and pitches ideas in that language for this request
(the same feel, not a replica); the critic ranks the ideas but the best one
built on each reference always stays among the chosen. A concept on a user
reference tells the designer to carry that language into `bg_prompt` in
concrete words. The plan card shows which recipe it borrows from. The
painter sees only `bg_prompt`, so the planner must name the concept's hero
subject there; a pale wash is not a picture.

## Scorecard

`backend/scripts/scorecard.py --brand <id> [--typeset <preset>] [--only a,b]`
runs fixed briefs end to end and has a vision judge grade each design 1-10 on
idea, typography, composition, imagery, brand and overall, calibrated against
a reference board. Output: `workspace/scorecards/<time>/report.md`.

## Chat: the user approves before anything is made

**One conversation per chat.** The agent keeps its message array across
replies (`backend/app/chat_context.py`): every user turn, tool call, tool
result and answer is stored in the chat file under `agent.log` (OpenAI chat
format, newest 80 messages, whole turns). Each reply sends that log plus one
user turn with what happened since the last reply: the user's messages with
their images (style references go to the agent as pictures) and app notices.
The agent's own cards and answers are not repeated; cards that change after
they are posted (proposal status, variants) go into the system prompt as they
stand now. The log moves on only when a reply succeeds.
Before sending, `backend/app/llm_messages.py` shapes the array per provider:
Gemini gets every tool call with its thought signature (Google's placeholder
`skip_thought_signature_validator` for calls another model made, else Gemini
answers 400); NVIDIA, Cloudflare and litellm get the plain OpenAI spec. Stored
images are paths and become pictures at send time (the newest 4; older ones
go as captions).

In the brand chat the agent never starts a run itself. Its `propose_design`
tool posts a **proposal card** (`backend/app/chat.py`, `frontend/src/components/ProposalCard.jsx`):

1. **Proposal** — the brief, number of variants (1–4), aspect ratio
   (`1:1`, `4:5`, `9:16`, `16:9`) and typography preset. The user can change all
   four, then approves: `POST /api/brands/{brand}/chats/{chat}/proposals/{msg}/approve`
   with `{brief, ratio, variants, typeset}`.
2. **Plan** — the creative director plans each variant only (`flow.plan_job`,
   saved as `job.plans`; nothing is painted). The planner is told the canvas ratio.
   While it plans, the card shows the stage it is at (`backend/app/brief/progress.py`:
   reading your references, pitching ideas, picking the strongest, designing,
   written as the card's `stage`) with a spinner and a clock from `planning_since`
   (`frontend/src/components/Working.jsx`; the same loader shows while a reply
   or a run step is pending).
   Each layout-first plan then goes through the design system and collision fix
   (`flow.settle_plans`), so the layout the user reviews is the one that gets
   painted. If edits move it again at generation, the result is written back to
   `job.plans`. The logo keeps its planned colourway unless it cannot be seen on
   the painting (contrast under 1.6), and the painter is told to keep a plain
   area behind it.
3. **Plan review** — the full plan per variant, as the director wrote it:
   concept, insight, focal point and style; the finished image; the design
   language (mood, typography, shapes, imagery); each colour and what it does;
   the composition; a to-scale layout map (live as the user edits); every text
   piece with its font, weight, colour, alignment, position and reason; every
   brand asset with its position, what it sits on and why (swap for another kit
   asset or remove it); shapes; and the background-scene prompt. Editable: name,
   finished image, design language, composition, text, assets, scene. Then **Generate**:
   `POST …/proposals/{msg}/generate` with `{edits: [{variant, name?, image_plan?,
   bg_prompt?, composition?, design_language?: {mood|typography|shapes|imagery},
   texts: {piece: text}, assets: {piece: asset_id | ""}}]}`. The review step reads
   the design language and composition too.
   Edits are checked first (`backend/app/brief/plan_edit.py`): a wrong piece
   index or an asset not in the kit is refused (400) and nothing starts.
4. **Generate** — `run_job` paints exactly the approved plans; progress shows
   in the run card as before.

Each step runs once per card: a second approve or generate returns 409.

## Assets, references and curation

**Two kinds of library item.** Every asset is an `element` (placed on the
canvas: logo, mascot, icon, product card) or a `reference` (inspiration only,
never placed). Ingest decides by vision; the user can switch it on the assets
page (`PATCH /api/brands/{brand}/assets/{asset} {cls}`), which sets
`role_lock: "user"`, and re-ingest never overrides a locked class
(`backend/app/ingest/roles.py`). Each reference gets a **style card**
(`backend/app/brief/style_cards.py`): one vision call → device, layout,
typography, colour, picture, why, mood, tags. Ingest makes up to 24 per run;
curation backfills up to 8 more when it needs them.

**Curation before planning** (`backend/app/brief/curate.py`). On approve, one
text call reads the request and a compact index of the whole library and
chooses elements (each with why), 2-4 references (each with what to borrow)
and gaps (what the library lacks). A vision call then looks at the chosen
references beside alternates on a contact sheet and confirms or swaps them.
Pinned items are always in; the logo joins when none was chosen. If the call
fails, the shortlist falls back to word ranking and the palette references.
The planner gets the shortlist (`brief/shortlist.py`) instead of the first 28
elements; carded references are also pitched in the idea round. Without a
shortlist (`/jobs` API, scorecard, tests) `plan_cohorts_llm` ranks as before.

**Gaps** (`backend/app/brief/gaps.py`), resolved in order:
1. `found` — the library has it after all (word search): it joins the shortlist;
2. `paint` — not a brand asset (a scene object, a seasonal motif): it goes to
   the design call as `paint_in_scene`, so the painter paints it;
3. `ask` — only the real thing will do (a product, a person, a partner logo):
   a blocking question card ("Upload it" / "Go without" / free text) and the
   plan waits. "Go without" drops the need, "Upload it" waits for a chat
   upload, free text becomes direction for the planner (`backend/app/chat_curation.py`).

The proposal card carries `shortlist {elements: [{id, name, why, png}],
references: [{id, name, borrow, png}]}` and `gaps [{need, resolution,
asset_id?, note}]`.

**In the chat** the agent has `ask_user` (a question card; ends its turn, at
most 3 before a proposal), `curate_assets` (shows the shortlist and gaps, plans
nothing), `pin_asset` and `find_assets` (results carry ids).

| Route | Body | Does |
|---|---|---|
| `PATCH /api/brands/{b}/assets/{asset}` | `{cls: "element"\|"reference"}` | switch and lock; a reference gets a card |
| `POST /api/brands/{b}/chats/{c}/upload` | multipart `files`, `use_as` = asset\|reference (default asset), `save` (default true) | save: into the library, ingested with the choice locked, then pinned; not saved: a chat-only reference (as `as_reference=true` did) or a chat-only pinned asset. SVG is refused as a reference |
| `POST /api/brands/{b}/chats/{c}/pins` | `{asset_id}` | → `{pins}` |
| `DELETE /api/brands/{b}/chats/{c}/pins/{asset}` | | → `{pins}` |
| `POST /api/brands/{b}/chats/{c}/messages/{msg}/answer` | `{answer}` | answers a question card once (409 after); resumes the agent, or the waiting plan |

A chat-only asset is stored with the chat and marked with `chat_id`: that
chat's designs can place it, the library never lists it.

### Current image-model path

- **Configured default for new Fal image edits:** `fal-ai/bytedance/seedream/v5/lite/edit`
- **Configured Fal text-to-image fallback:** `fal-ai/bytedance/seedream/v5/lite/text-to-image`
- **Backend selector:** `IMAGE_BACKEND=fal`
- Model routes can be overridden with `FAL_IMAGE_MODEL` and `FAL_T2I_MODEL`.
- `IMAGE_BACKEND=openai` paints with `OPENAI_IMAGE_MODEL` (default `gpt-image-2.5-flare`);
  `OPENAI_IMAGE_MODE=direct|batch` picks direct Images API calls or one Batch API
  job per group of parallel draws (see SETUP.md). The art-only reference is
  drawn on white (transparent holes would be painted back as dark smudges). No
  mask is sent: the prompt says the blank canvas is empty and asks for a
  full-bleed scene behind the pieces.

The model is responsible for the background, not exact copy composition. For an
edit, Image Content Agent sends the art-only reference (no text) and asks for a text-free
scene around the mapped foreground. Since edit models can copy or
reinterpret visible reference pixels, the final compositor draws the real text
and assets again. That preserves the exact foreground but **does not guarantee**
that the model never echoes it in the background.

## Example stages (reference mode, Headspace)

Independently created illustrative concepts, not official Headspace campaigns.
The kit is the public-domain Headspace logo (Wikimedia Commons) in a dark and a
white colourway, the palette and type. Each run adds one style reference in chat
("Use as style reference"): screenshots of Headspace's own posts and website.
The agent learns their design language (composition, shapes, colour, mood),
never their words or artwork. Gemini planned, Cloudflare FLUX.2 klein painted.
A is layout-first; in B the review found lettering in the first painting and
repainted it background-first. Flat illustration suits FLUX.2 klein; brands
whose hero is a physical product (bottles, cans, labels) need a model that
holds the product consistent. The page uses curated static exports; it needs no
job records at runtime.

| Run | Style reference | Layout (transparent) | Painted background | Final composite |
|---|---|---|---|---|
| **A · "Wind down tonight"** | ![posts reference](../frontend/public/workflow/examples/headspace-a-reference.jpg) | ![layout](../frontend/public/workflow/examples/headspace-a-layout.png) | ![background](../frontend/public/workflow/examples/headspace-a-background.jpg) | ![final](../frontend/public/workflow/examples/headspace-a-final.jpg) |
| **B · "Breathe into stress"** | ![website reference](../frontend/public/workflow/examples/headspace-b-reference.jpg) | ![layout](../frontend/public/workflow/examples/headspace-b-layout.png) | ![background](../frontend/public/workflow/examples/headspace-b-background.jpg) | ![final](../frontend/public/workflow/examples/headspace-b-final.jpg) |

Transparent layout images are PNGs. The website places them on a dark
checkerboard so light copy on transparent space stays visible.

## What can be produced and edited

- Multiple layout concepts from one brief, including square, portrait, story and
  landscape aspect ratios.
- Brand-oriented social ads, campaign posters, promotional tiles, and other
  image-and-copy compositions.
- Live text layers with exact strings, font styling, color, alignment and bounds.
- Separate image layers for brand assets, separate shape layers, and a
  background raster.
- Iterations that target copy, geometry, asset selection, or background rather
  than regenerating a flattened final.
- Stage artifacts for inspection: layout proof, model reference, fill prompt,
  generated background, final composition and manifest.

## Artifact structure

Generated runtime jobs are stored under:

```text
workspace/brands/<brand-id>/jobs/<job-id>/
├── <variant>_layout.png       # transparent foreground proof
├── <variant>_bg_wire.png      # recorded reference used for background fill
├── <variant>_bg.png           # generated background raster
├── <variant>_design.png       # preview composite
└── manifest.json              # background + editable layer descriptions
```

The manifest represents the final composition as a background raster plus typed
layers (`image`, `shape`, and `text`). The editor can therefore change an
individual piece without treating the whole design as one image.

The workflow page is a static React view at `/workflow`. Its images live in
`frontend/public/workflow/examples/`, so deploying the frontend does not require
copying workspace asset catalogs or job/database state.
