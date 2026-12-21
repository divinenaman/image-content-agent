/** True while a reply is due: the last message is the user's and is not a
 * note (a dropped style reference is a note: no reply ever comes for it). */
export function awaitingReply(messages) {
  const last = messages?.[messages.length - 1];
  return Boolean(last && last.role === "user" && !last.note);
}
