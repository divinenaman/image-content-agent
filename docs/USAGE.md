# Usage

Everything runs in the browser at http://localhost:5173 (start the servers as in
[SETUP.md](SETUP.md)). The examples use a brand id `acme`; use your own.

> The pipeline plans the ad before any pixels: exact copy, the real logo and
> shapes are laid out first, the image model paints only the scene, and code
> composites the two. The result is a layered canvas you keep editing. See
> [WORKFLOW.md](WORKFLOW.md) for the stages.

## 1. Add a brand

On **`/`**, create a brand and pick its typography preset. Open it (**`/b/acme`**)
and drop in its kit:

- **Logos and marks** (ideally a light and a dark colourway), icons, mascots,
  product cut-outs: placed on the canvas as real assets.
- **Brand imagery** (campaign images, scenes): read for the art style and used as
  inspiration, never pasted.
- **A brand-guide PDF**, if you have one: palette, logo rules and type are read
  from it.

Ingest indexes every asset (class, colours, use cases, quality and colourway
warnings) and writes the brand's rules: palette, art style, design voice, logo
rules. The sidebar groups assets by folder; search and filter by kind, colour or
use case.

## 2. Ask for a creative in chat

Open **Chat** for the brand (`/b/acme/chat`) and describe what you want, e.g.
*"A 4:5 Instagram post for our summer sale: 'Up to 40% off', CTA 'Shop now'."*

- **Style references** (optional): attach images with **Use as style reference**.
  The agent learns their design language (composition, light, texture, props,
  mood) and pitches ideas in it; their words and logos are never copied.
- The agent may ask a question, then posts a **proposal**: the brief, aspect
  ratio, number of variants and type preset. Edit any of them and **approve**.
- The **design plan** card follows: each variant's idea, exact copy and the
  painter prompt (view or copy it). Edit copy or the prompt, then **generate**.

A chat keeps one conversation with the agent, so follow-ups ("make it warmer",
"try a darker version") build on what came before.

## 3. Watch it build

Each variant shows its steps as they happen: layout, painting, review rounds
(placement and readability fixes, logo colourway switches) and the final
design. The reviewer ranks the variants and marks a winner. The job page
(**`/b/acme/j/:jobId`**) has the full trail with every artifact.

## 4. Edit the result

Click **Edit** (`/b/acme/j/:jobId/e/generated`).

- **Left**: drafts (`generated`, `edit-1`, …) and the instruction box.
- **Center**: the layered canvas — painted background underneath, live text,
  logo and shape layers above. Drag, resize, retype.
- **Right**: layer list, review notes and the trail.

| Instruction | What happens |
|-------------|--------------|
| `change headline to 'Books done. Life on.'` | the text layer updates instantly, in the brand font and colour |
| `make the background warmer` | only the background is repainted; live layers stay |
| `change the cta to 'Get started'` | the CTA label updates; its pill resizes with it |

Every edit adds a draft you can return to. Old jobs stay editable.

## API (optional)

```bash
curl -X POST localhost:8000/api/brands/acme/jobs \
  -H 'content-type: application/json' \
  -d '{"use_case":"Summer sale: Up to 40% off","ratio":"4:5","variants":2}'
curl -X POST localhost:8000/api/brands/acme/jobs/<job_id>/run   # run the pipeline
curl localhost:8000/api/brands/acme/jobs/<job_id>               # poll status → done
curl localhost:8000/api/brands/acme/jobs/<job_id>/manifest      # layered manifest
curl -X POST localhost:8000/api/brands/acme/jobs/<job_id>/edits \
  -H 'content-type: application/json' \
  -d '{"parent":"generated","instruction":"change headline to '\''Books done. Life on.'\''"}'
```
