/** Chat upload: the user's choice (asset or reference, saved or not) as form fields. */

export const USE_AS = ["asset", "reference"];

/** FormData for POST /chats/{id}/upload: files + use_as + save. */
export function buildChatUploadForm(files, { useAs = "asset", save = true } = {}) {
  const fd = new FormData();
  Array.from(files || []).forEach((f) => fd.append("files", f));
  fd.append("use_as", useAs === "reference" ? "reference" : "asset");
  fd.append("save", save ? "true" : "false");
  return fd;
}

/** One line telling the user what the upload will do. */
export function uploadSummary(count, { useAs = "asset", save = true } = {}) {
  const what = `${count} file${count === 1 ? "" : "s"}`;
  const role = useAs === "reference" ? "as style reference" : "as brand asset";
  return `${what} ${role}${save ? ", saved to the brand library" : ", this chat only"}`;
}
