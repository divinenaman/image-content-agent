// Map a workspace file path (absolute or "workspace/..."-relative) to the
// backend's static mount: /files/<path inside the workspace>.
export function fileUrl(path) {
  if (!path) return "";
  const p = String(path);
  if (p.startsWith("http") || p.startsWith("/files/") || p.startsWith("data:") || p.startsWith("/api/")) return p;
  const marker = "workspace/";
  const i = p.lastIndexOf(marker);
  const rel = i >= 0 ? p.slice(i + marker.length) : p.replace(/^\/+/, "");
  return `/files/${rel.split("/").map(encodeURIComponent).join("/")}`;
}
