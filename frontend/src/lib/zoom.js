// Tiny global lightbox store: any image can open the shared <Lightbox />.
const listeners = new Set();
let current = null;

function emit() {
  listeners.forEach((fn) => fn(current));
}

export function openZoom(url, caption = "") {
  current = url ? { url, caption } : null;
  emit();
}

export function closeZoom() {
  current = null;
  emit();
}

export function onZoomChange(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

// Spread onto an <img>: click to zoom.
export function zoomProps(url, caption = "") {
  return {
    onClick: (e) => {
      e.stopPropagation();
      openZoom(url, caption);
    },
    style: { cursor: "zoom-in" },
  };
}
