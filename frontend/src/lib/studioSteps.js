// The Studio's build steps for one variant, in the order it was made.
// Layout-first: layout → reference sent → painted background → design.
// Background-first: painted background → pieces placed on it → design.
// Each step is shown on its own (never layered over another image): the
// wireframe is the only transparent one; the reference is opaque white.

// mid-tone checks behind a transparent wireframe: white copy and dark copy both show
export const WIREFRAME_BACKDROP = "repeating-conic-gradient(#9aa3b2 0% 25%, #aab2bf 0% 50%) 0 0/22px 22px";

function folderOf(path) {
  const p = String(path || "");
  const i = p.lastIndexOf("/");
  return i >= 0 ? p.slice(0, i) : "";
}

// The wireframe (every piece on a transparent canvas). Older jobs stored the
// reference under layout_image; their wireframe sits beside the design.
function wireframeOf(v) {
  if (v.layout_image && v.layout_image !== v.ref_image) return v.layout_image;
  const dir = folderOf(v.image);
  return dir && v.id ? `${dir}/${v.id}_layout.png` : "";
}

export function studioSteps(v) {
  if (!v) return [];
  const bgFirst = v.trajectory === "bg";
  const background = v.history?.[0] || "";
  const layout = {
    key: "layout",
    label: bgFirst ? "pieces placed on the painting" : "layout",
    caption: bgFirst
      ? "Copy, art and logo where the art director placed them on the painted scene."
      : "Copy, art and logo at their planned positions, before anything is painted.",
    src: wireframeOf(v),
    transparent: true,
  };
  const reference = {
    key: "reference",
    label: "sent to the model",
    caption: "The reference image the model painted around: brand art and logo on white.",
    src: v.ref_image || "",
    transparent: false,
  };
  const painted = {
    key: "background",
    label: v.fill_error ? "flat-field fallback" : "background painted",
    caption: v.fill_error
      ? "Painting failed; a flat colour field stands in."
      : "What the image model painted. No copy, art or logo: those are placed on top.",
    src: background,
    transparent: false,
  };
  const design = {
    key: "design",
    label: v.fill_error ? "design (fallback background)" : "final design",
    caption: "The painting with the real copy, art and logo composited on top.",
    src: v.image || "",
    transparent: false,
  };
  const order = bgFirst ? [painted, layout, design] : [layout, reference, painted, design];
  return order.filter((s) => s.src);
}

export function studioReference(v) {
  if (v?.ref_image) {
    return {
      src: v.ref_image,
      caption:
        "Only the brand art and logo at their final positions, on white. Copy is never sent: the prompt names where it goes.",
    };
  }
  return {
    src: "",
    caption:
      v?.trajectory === "bg"
        ? "No reference image: background-first paints a clean scene from the prompt alone, then the pieces are placed on it."
        : "No reference image: this background was painted from the prompt alone.",
  };
}
