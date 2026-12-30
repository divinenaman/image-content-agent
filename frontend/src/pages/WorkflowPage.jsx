import React from "react";

// Reference mode, Headspace: the same kit with two different style references.
// Produced by the current pipeline (chat → Gemini plan → FLUX.2 klein paint → review).
const EXAMPLES = [
  {
    id: "a",
    layoutBg: "dark",
    title: "“Wind down tonight”",
    note: "4:5 Instagram post · reference: two Headspace Instagram posts",
    badge: "Gemini plans · FLUX.2 klein paints · layout-first",
    reference: "/workflow/examples/headspace-a-reference.jpg",
    referenceNote: "Bold flat colour fields, rounded props and sleepy characters, small sparkles, a calm night palette.",
    prompt:
      "Flat 2D vector illustration of a serene night sky with a deep night purple solid background. A soft yellow crescent moon swoops gracefully across the lower portion with a few tiny sparkling yellow dots drifting upward. Clean minimalist graphic style with solid colour fields…",
  },
  {
    id: "b",
    layoutBg: "light",
    title: "“Breathe into stress”",
    note: "4:5 Instagram post · reference: the Headspace website’s pink banner",
    badge: "Gemini plans · FLUX.2 klein paints · repainted background-first after review",
    reference: "/workflow/examples/headspace-b-reference.jpg",
    referenceNote: "Soft pink field, friendly flat shapes in orange, yellow and blue, lots of calm space.",
    prompt:
      "Flat vector illustration on a solid soft pastel pink background. On the left side, a friendly rounded character profile in solid electric blue with eyes peacefully closed, exhaling a single continuous monoline spiral in sunshine yellow that loops outward…",
  },
];

const PRODUCT_EXAMPLE = {
  id: "lays",
  layoutBg: "dark",
  title: "“Lay's Classic — Full Nutrient Guide”",
  note: "4:5 product breakdown · subject_refs + vision-grounded callout arrows",
  badge: "subject_refs paint · vision grounds targets · code draws elbow arrows",
  reference: "/workflow/examples/lays-reference.jpg",
  referenceNote: "Front-facing Lay's Classic studio packshot passed via subject_refs so the bag, logo, and foil sheen stay faithful.",
  prompt:
    "Commercial dark-mode studio food photograph on a clean matte obsidian charcoal (#0E1014) background. Place the exact classic bright yellow Lay's Classic potato chips foil bag from the reference image in the lower-right third, slightly angled with three golden salted potato chips resting at its base. Keep the top strip and left half clean matte charcoal for typography and callout lines…",
  stages: [
    { key: "reference", title: "01 · Product ref", detail: "Studio packshot passed via subject_refs to preserve the real bag and branding.", img: "/workflow/examples/lays-reference.jpg" },
    { key: "layout", title: "02 · Grounded layout", detail: "Nutrient copy, summary pill, and elbow arrows snapped by vision to bag & chips.", checkerboard: true, img: "/workflow/examples/lays-layout.png" },
    { key: "background", title: "03 · Paint", detail: "Text-free studio scene painted around the negative space from subject_refs.", img: "/workflow/examples/lays-background.jpg" },
    { key: "final", title: "04 · Composite + review", detail: "Code composites live text, pill, and crisp vector arrows onto the scene.", img: "/workflow/examples/lays-final.jpg" },
  ],
};

const STAGES = [
  { key: "kit", title: "01 · Brand kit", detail: "Logo in two colourways, palette (Headspace Orange #F47D31), type and logo rules." },
  { key: "layout", title: "02 · Layout", detail: "Exact copy and the real logo placed on a transparent canvas.", checkerboard: true },
  { key: "background", title: "03 · Paint", detail: "A text-free scene in the reference's look, around the layout." },
  { key: "final", title: "04 · Composite + review", detail: "Code draws the layout on the scene; a vision judge checks it." },
];

const stageImage = (example, key) =>
  key === "kit"
    ? "/workflow/examples/headspace-kit.jpg"
    : `/workflow/examples/headspace-${example.id}-${key}.${key === "layout" ? "png" : "jpg"}`;

const PIPELINE = [
  ["Chat", "brief · brand kit · style references"],
  ["Propose + approve", "ratio · variants · type preset"],
  ["Plan", "ideas · copy · placements · painter prompt"],
  ["Paint", "layout-first or background-first"],
  ["Review", "vision judge fixes, ranks variants"],
  ["Edit + export", "live layers · repaint background"],
];

export default function WorkflowPage() {
  return (
    <main className="workflow-page">
      <header className="workflow-intro">
        <div className="workflow-kicker">IMAGE CONTENT AGENT · BRAND KIT + REFERENCE → LAYERED AD</div>
        <h1>Brand kit in. Editable creative out.</h1>
        <p>
          A chat agent turns a brief, the brand kit and any style references you drop in into
          a plan you approve. The image model paints only the scene; code places the real logo
          and live text, and a vision judge reviews the result. You get a layered canvas, not a
          flattened image.
        </p>
      </header>

      <section className="workflow-pipeline" aria-label="End-to-end pipeline">
        {PIPELINE.map(([title, detail], index) => (
          <React.Fragment key={title}>
            <div className="workflow-node">
              <b>{title}</b>
              <span>{detail}</span>
            </div>
            {index < PIPELINE.length - 1 && (
              <span className="workflow-arrow" aria-hidden="true">→</span>
            )}
          </React.Fragment>
        ))}
      </section>

      <section className="workflow-technical">
        <div className="workflow-section-heading">
          <div>
            <div className="workflow-kicker">REFERENCE MODE · HEADSPACE</div>
            <h2>Same brand kit, two references, two looks.</h2>
          </div>
          <p>
            Not a replica: the agent learns each reference's composition, lighting, props and
            mood, and pitches ideas in that language. Words and logos in a reference are never
            copied; the brand's own logo and copy are placed by code.
          </p>
        </div>

        {EXAMPLES.map((example) => (
          <article className="workflow-example" key={example.id}>
            <div className="workflow-example-heading">
              <div>
                <h3>{example.title}</h3>
                <p>{example.note}</p>
              </div>
              <span className="workflow-model-badge">{example.badge}</span>
            </div>
            <figure className="workflow-reference">
              <img src={example.reference} alt={`Style reference for ${example.title}`} loading="lazy" />
              <figcaption>
                <b>Style reference</b>
                <span>{example.referenceNote}</span>
              </figcaption>
            </figure>
            <div className="workflow-stage-grid">
              {STAGES.map((stage) => (
                <figure className="workflow-stage" key={stage.key}>
                  <div className={`workflow-stage-image${stage.checkerboard ? ` checkerboard ${example.layoutBg}` : ""}`}>
                    <img src={stageImage(example, stage.key)} alt={`Headspace — ${stage.title}`} loading="lazy" />
                  </div>
                  <figcaption>
                    <b>{stage.title}</b>
                    <span>{stage.detail}</span>
                  </figcaption>
                </figure>
              ))}
            </div>
            <div className="workflow-layer-strip">
              <div>
                <b>Painter brief, from the plan</b>
                <span className="workflow-prompt">“{example.prompt}”</span>
              </div>
              <div className="workflow-layer-tags" aria-label="Editable layer types">
                {["Background", "Brand asset", "Text"].map((layer) => (
                  <span key={layer}>{layer}</span>
                ))}
              </div>
            </div>
          </article>
        ))}
      </section>

      <section className="workflow-technical">
        <div className="workflow-section-heading">
          <div>
            <div className="workflow-kicker">PRODUCT SPEC + NUTRITION GUIDE · LAY'S CLASSIC</div>
            <h2>Real product in. Grounded callouts out.</h2>
          </div>
          <p>
            Pass a product packshot via <code>subject_refs</code> and declare callout targets.
            The image model stages the product in clean negative space, vision locates each part
            on the painted scene, and code draws editable elbow arrows and nutrition copy.
          </p>
        </div>

        <article className="workflow-example">
          <div className="workflow-example-heading">
            <div>
              <h3>{PRODUCT_EXAMPLE.title}</h3>
              <p>{PRODUCT_EXAMPLE.note}</p>
            </div>
            <span className="workflow-model-badge">{PRODUCT_EXAMPLE.badge}</span>
          </div>
          <figure className="workflow-reference">
            <img src={PRODUCT_EXAMPLE.reference} alt={`Product reference for ${PRODUCT_EXAMPLE.title}`} loading="lazy" />
            <figcaption>
              <b>Product reference (subject_refs)</b>
              <span>{PRODUCT_EXAMPLE.referenceNote}</span>
            </figcaption>
          </figure>
          <div className="workflow-stage-grid">
            {PRODUCT_EXAMPLE.stages.map((stage) => (
              <figure className="workflow-stage" key={stage.key}>
                <div className={`workflow-stage-image${stage.checkerboard ? ` checkerboard ${PRODUCT_EXAMPLE.layoutBg}` : ""}`}>
                  <img src={stage.img} alt={`Lay's Classic — ${stage.title}`} loading="lazy" />
                </div>
                <figcaption>
                  <b>{stage.title}</b>
                  <span>{stage.detail}</span>
                </figcaption>
              </figure>
            ))}
          </div>
          <div className="workflow-layer-strip">
            <div>
              <b>Painter brief, from the plan</b>
              <span className="workflow-prompt">“{PRODUCT_EXAMPLE.prompt}”</span>
            </div>
            <div className="workflow-layer-tags" aria-label="Editable layer types">
              {["Background", "Text", "Arrow callout", "Pill"].map((layer) => (
                <span key={layer}>{layer}</span>
              ))}
            </div>
          </div>
        </article>
      </section>

      <section className="workflow-details">
        <article>
          <div className="workflow-kicker">DATA FLOW</div>
          <h2>Models propose. Code owns fidelity.</h2>
          <ol>
            <li><b>Ingest:</b> index the brand kit into placeable elements (logos, icons, mascots) and references, with palette and rules.</li>
            <li><b>Chat:</b> the agent keeps one conversation per chat, reads your style references and proposes ratio, variants and type; you approve.</li>
            <li><b>Plan:</b> ideas from design recipes and your references; a critic keeps the strongest (always one built on your reference); the designer writes exact copy, placements and the painter prompt.</li>
            <li><b>Paint:</b> layout-first (the painter sees the wireframe) or background-first (a vision art director places the pieces on the scene). OpenAI gpt-image or Cloudflare FLUX.2 klein; the painter draws no text or logos.</li>
            <li><b>Review + package:</b> a vision judge fixes placement and readability, ranks the variants, and the winner is saved as a layered manifest.</li>
          </ol>
        </article>
        <article>
          <div className="workflow-kicker">WHAT YOU CAN DO NEXT</div>
          <h2>Iterate at the layer you mean.</h2>
          <ul>
            <li>Drop a style reference in chat to change the look without changing the brand.</li>
            <li>Edit the plan (copy, painter prompt) before anything is painted.</li>
            <li>Rewrite or restyle text without asking an image model to redraw it.</li>
            <li>Move, resize, or replace brand assets and shapes on the canvas.</li>
            <li>Repaint the background while the live foreground layers stay.</li>
            <li>View or copy the exact painter prompt for every variant.</li>
          </ul>
        </article>
      </section>
      <p className="workflow-disclaimer">
        Illustrative, independently created examples—not official Headspace campaigns or
        endorsements. The logo is the public-domain Headspace logo from Wikimedia Commons. The
        style references are screenshots of Headspace's own posts and website, used only as
        style input; their words and artwork are not reused.
      </p>
    </main>
  );
}
