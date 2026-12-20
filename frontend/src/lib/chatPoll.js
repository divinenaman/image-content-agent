/** Change signature of a polled chat thread: the whole payload, so any patch
 *  (images, text, plan, wait, status) re-renders, not only new messages. */
export function chatSignature(chat) {
  return JSON.stringify(chat ?? null);
}
